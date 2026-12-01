"""Stage-2 blind-physics pilot: anonymized schedules and unknown-zone multi-utility repair."""

import argparse
import csv
import json
import math
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from methods import (anonymize_schedules, apply_schedule_map,
                     diagnostics_split, model_context, open_loss,
                     ranked_schedule_edits)
from pilot import parse_json_action
from simulation import (CASES, HEAT, WEATHER, InvalidThermostatReference,
                        fetch, load_case, patched, save, score_multi,
                        traces_multi)

HARD_SYSTEM = """Repair one incorrect thermal schedule reference in an EnergyPlus building model.
Temperature schedule names have been anonymized (TEMP_SCH_01, ...).
Return one JSON object with exactly three string keys: object, field, schedule.
Use an existing ThermostatSetpoint:DualSetpoint object, one of its two temperature
schedule reference fields, and an existing temperature schedule. Use only the supplied evidence."""

# Regime 2A: known zone, anonymized schedules (4 models up to 298k prompt tokens)
# Regime 2B: unknown zone + anonymized schedules, facility Electricity + NaturalGas only (2 models)
STAGE2_SPECS = [
    ("SmallOffice", "anonymized_known_zone"),
    ("MediumOffice", "anonymized_known_zone"),
    ("MidriseApartment", "anonymized_known_zone"),
    ("SmallHotel", "anonymized_known_zone"),
    ("Warehouse", "unknown_zone_multi_utility"),
    ("FullServiceRestaurant", "unknown_zone_multi_utility"),
]
STAGE2_ARMS = ("bm25", "nogeom_hvac", "full")
COUNTERS = ("proposals", "new_completions", "prompt_tokens", "cached_tokens",
            "completion_tokens", "reasoning_tokens", "cost_usd")


def _case_by_name(name):
    for c in CASES:
        if c[0] == name:
            return c
    raise KeyError(name)


def _eval_stage2(action, broken, simulate, refs, include_zone):
    try:
        candidate = patched(broken, action)
    except ValueError as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": str(exc)}
    try:
        pub = simulate(candidate, 8, include_zone)
    except InvalidThermostatReference as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": "EnergyPlus rejected this proposal."}
    fb = diagnostics_split(refs[(8, include_zone)], pub, include_zone=include_zone)
    try:
        hid = simulate(candidate, 22, include_zone)
        true_zone_rmse_c = None
        if not include_zone:
            true_hid = simulate(candidate, 22, True)
            true_zone_rmse_c = score_multi(refs[(22, True)], true_hid, include_zone=True)["zone_rmse_c"]
        res = score_multi(refs[(22, include_zone)], hid, include_zone=include_zone, true_zone_rmse_c=true_zone_rmse_c)
    except InvalidThermostatReference as exc:
        res = {"pass": False, "error": str(exc)}
    return res, fb


def run_stage2_case(name, regime, work, exe, weather, api, arms=STAGE2_ARMS, max_rounds=3):
    case = _case_by_name(name)
    _, _, zone, field, _ = case
    clean_orig, broken_orig, oracle_orig = load_case(work, exe, case)
    clean, orig_to_anon, _ = anonymize_schedules(clean_orig)
    broken = apply_schedule_map(broken_orig, orig_to_anon)
    oracle = {**oracle_orig, "schedule": orig_to_anon[oracle_orig["schedule"]]}
    month = 1 if field == HEAT else 7
    include_zone = (regime == "anonymized_known_zone")

    def simulate(model, day, with_zone):
        return traces_multi(work, exe, weather, model, zone if with_zone else None, month, day)

    refs = {}
    faults = {}
    for d in (8, 22):
        refs[(d, True)] = simulate(clean, d, True)
        faults[(d, True)] = simulate(broken, d, True)
        if not include_zone:
            refs[(d, False)] = simulate(clean, d, False)
            faults[(d, False)] = simulate(broken, d, False)

    dmg_open = score_multi(refs[(8, include_zone)], faults[(8, include_zone)], include_zone=include_zone)
    dmg_hid = score_multi(refs[(22, include_zone)], faults[(22, include_zone)], include_zone=include_zone)
    if dmg_open["pass"] or dmg_hid["pass"]:
        raise RuntimeError(f"Stage-2 fault not observable on {name} ({regime}): open={dmg_open}, hid={dmg_hid}")

    ora_res, _ = _eval_stage2(oracle, broken, simulate, refs, include_zone)
    if not ora_res["pass"]:
        raise RuntimeError(f"Oracle failed on {name} ({regime}): {ora_res}")

    rows = [
        {"case": name, "regime": regime, "method": "damaged", **dmg_hid,
         "open_elec_nrmse": dmg_open["elec_nrmse"], "open_gas_nrmse": dmg_open["gas_nrmse"]},
        {"case": name, "regime": regime, "method": "oracle", "action": oracle, **ora_res},
    ]
    if include_zone:
        # Run fair classical search (up to max_rounds proposals) when zone is known
        init_fb = diagnostics_split(refs[(8, True)], faults[(8, True)], include_zone=True)
        init_res = init_fb["weekday_observed_minus_reference"] + init_fb["weekend_observed_minus_reference"]
        best_loss = open_loss(init_res, init_res)
        best_res = {**dmg_hid, "action": None}
        proposals = 0
        for idx, edit in enumerate(ranked_schedule_edits(broken, zone), 1):
            if idx > max_rounds:
                break
            proposals += 1
            res, fb = _eval_stage2(edit, broken, simulate, refs, True)
            if "weekday_observed_minus_reference" in fb:
                rvec = fb["weekday_observed_minus_reference"] + fb["weekend_observed_minus_reference"]
                loss = open_loss(rvec, init_res)
                if loss < best_loss:
                    best_loss = loss
                    best_res = {**res, "action": edit}
            if best_loss == 0:
                break
        rows.append({"case": name, "regime": regime, "method": f"classical_search_r{max_rounds}",
                     "proposals": proposals, **best_res})

    if api is None:
        return rows

    init_fb = diagnostics_split(refs[(8, include_zone)], faults[(8, include_zone)], include_zone=include_zone)
    diag_json = json.dumps(init_fb, separators=(",", ":"))
    init_res = init_fb["weekday_observed_minus_reference"] + init_fb["weekend_observed_minus_reference"]

    for arm in arms:
        evidence = model_context(broken, zone if include_zone else None, arm)
        if include_zone:
            head = f"Model records:\n{evidence}\nAffected zone: {zone}\nOpen-week weekday/weekend errors: {diag_json}"
        else:
            head = f"Model records:\n{evidence}\nAffected zone: UNKNOWN (withheld; use building-wide electricity & gas residuals).\nOpen-week weekday/weekend errors: {diag_json}"
        messages = [{"role": "system", "content": HARD_SYSTEM},
                    {"role": "user", "content": head}]
        best_loss = open_loss(init_res, init_res)
        selected = {"action": None, "selected_round": 0, **dmg_hid}
        totals = Counter()
        for step in range(1, max_rounds + 1):
            label = f"stage2/{regime}/{name}/{arm}/{step}"
            record = api.call(label, list(messages), None)
            action = parse_json_action(record["content"], record["finish_reason"])
            if action is None:
                res, pub = {"pass": False, "error": "Invalid or incomplete JSON"}, {"invalid": "Invalid or incomplete JSON"}
            else:
                res, pub = _eval_stage2(action, broken, simulate, refs, include_zone)
            loss = None
            if "weekday_observed_minus_reference" in pub:
                rvec = pub["weekday_observed_minus_reference"] + pub["weekend_observed_minus_reference"]
                loss = open_loss(rvec, init_res)
                if loss < best_loss:
                    best_loss = loss
                    selected = {"action": action, "selected_round": step, **res}
            usage = record["usage"]
            details = usage.get("prompt_tokens_details") or {}
            cached = details.get("cached_tokens") or 0
            r_tok = record.get("reasoning_tokens") or 0
            new_comp = not record.get("replayed", False)
            measured = {
                "proposals": 1,
                "new_completions": int(new_comp),
                "prompt_tokens": usage["prompt_tokens"],
                "cached_tokens": cached,
                "completion_tokens": usage["completion_tokens"],
                "reasoning_tokens": r_tok,
                "cost_usd": record["cost_usd"],
            }
            totals.update(measured)
            rows.append({
                "case": name, "regime": regime, "method": f"{arm}_{step}", "round": step,
                "action": action, "open_loss": loss, **res, **measured,
                "cache_write_tokens": details.get("cache_write_tokens"),
                "completion_id": record.get("completion_id"),
                "payload_sha256": record.get("payload_sha256"),
                "finish_reason": record["finish_reason"],
                "elapsed_s": record["elapsed_s"],
                "usage": usage,
            })
            if best_loss == 0 or step == max_rounds:
                break
            messages.append({"role": "assistant", "content": record["content"] or "{}"})
            messages.append({"role": "user", "content": "Open-week evaluation of your previous proposal: " + json.dumps(pub)})
        rows.append({"case": name, "regime": regime, "method": f"{arm}_selected",
                     **selected, "open_loss": best_loss, **{k: totals[k] for k in COUNTERS}})
    return rows


def export_stage2(directory, rows, expected):
    methods = defaultdict(list)
    for r in rows:
        methods[r["method"]].append(r)
    summary = {
        m: {"cases": len(g), "passed": sum(x["pass"] for x in g),
            "pass_fraction": sum(x["pass"] for x in g) / len(g),
            **{k: sum(x.get(k, 0) for x in g) for k in COUNTERS}}
        for m, g in methods.items()
    }
    attempts = [r for r in rows if "usage" in r]
    totals = {k: sum(r.get(k, 0) for r in attempts) for k in COUNTERS}
    save(directory / "results.json", {
        "planned_cases": expected, "completed_cases": len(methods["oracle"]),
        "experiment_totals": totals, "methods": summary, "rows": rows,
    })
    fields = list(dict.fromkeys(k for r in rows for k in r if k != "usage"))
    with (directory / "results.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "action": json.dumps(r.get("action"))})
    return summary, totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["controls", "kimi"])
    parser.add_argument("--energyplus", default=shutil.which("energyplus"))
    parser.add_argument("--work", type=Path, default=Path("runs"))
    parser.add_argument("--budget-usd", type=float, default=5.0)
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--arms", nargs="+", choices=STAGE2_ARMS, default=list(STAGE2_ARMS))
    args = parser.parse_args()
    if not args.energyplus or not math.isfinite(args.budget_usd) or args.budget_usd <= 0:
        parser.error("Provide --energyplus PATH and positive finite budget")
    exe = Path(args.energyplus).resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("EnergyPlus 22.1.0 (ed759b17ee) is required")
    work = args.work.resolve()
    directory = work / "stage2" / args.mode
    directory.mkdir(parents=True, exist_ok=True)
    api = None
    if args.mode == "kimi":
        from kimi_client import MeteredClient
        api = MeteredClient(directory, args.budget_usd)
    weather = fetch(work, "weather", WEATHER, "c48d6ffdc7f64ebd7a1293515ffd6154c6a6dd68")
    rows = []
    for name, regime in STAGE2_SPECS:
        rows.extend(run_stage2_case(name, regime, work, exe, weather, api, args.arms, args.max_rounds))
        summary, totals = export_stage2(directory, rows, len(STAGE2_SPECS))
        print(f"{name} ({regime}) complete", flush=True)
    print(json.dumps({"totals": totals, "methods": summary}, indent=2))


if __name__ == "__main__":
    main()
