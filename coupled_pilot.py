"""Stage-2C coupled two-fault plant/loop pilot: anonymized schedules, unknown objects, multi-utility."""

import argparse
import copy
import csv
import json
import math
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from methods import (anonymize_schedules, apply_schedule_map,
                     diagnostics_split, model_context, open_loss)
from simulation import (CLIMATES_3, DUAL, HEAT, COOL, SPM, SPM_FIELD, WEATHER,
                        InvalidThermostatReference, fetch, load_case,
                        max_conditioned_zone_rmse, patched_any, save,
                        score_multi, traces_all_zones, traces_multi)

COUPLED_SYSTEM = """Repair one or two incorrect thermal schedule references in an EnergyPlus building model.
Temperature schedule names have been anonymized (TEMP_SCH_01, ...).
The faulty objects are NOT identified by zone or subsystem; diagnose them from building-wide weekday/weekend
electricity and natural-gas residuals and the model's HVAC/plant/schedule graph.
Return strictly a JSON array of 1 or 2 edit objects, each with exactly three string keys:
{"object": "<object_name>", "field": "<field_name>", "schedule": "<TEMP_SCH_XX>"}.
Valid objects are ThermostatSetpoint:DualSetpoint (heating/cooling setpoint schedule fields)
and SetpointManager:Scheduled (schedule_name). Use only the supplied evidence."""

# Four large commercial models (19-55 zones, 326k-829k chars), each with 2 coupled SetpointManager:Scheduled faults
# sharing a unique plant/chilled-water schedule (0 peer managers retain the gold schedule).
COUPLED_CASES = [
    ("LargeOffice", "e261f37053feb859eca1ff7574ab4b9ab1d2c69f", 1,
     ["HeatSys1 Boiler Setpoint Manager", "HeatSys1 Loop Setpoint Manager"], "HTGSETP_SCH"),
    ("PrimarySchool", "5ef8458a534bfb60d13229c6dfc658254c61abfd", 1,
     ["HeatSys1 Boiler Setpoint Manager", "HeatSys1 Loop Setpoint Manager"], "HTGSETP_SCH"),
    ("SecondarySchool", "22727391d6527f13b36b3729922d86788c70c92f", 7,
     ["CoolSys1 Chiller Setpoint Manager", "CoolSys1 Loop Setpoint Manager"], "HTGSETP_SCH"),
    ("Hospital", "28ada18a6711a3fe5c5ea5398ed8e5ddf6ce14df", 7,
     ["CoolSys1 Chiller Setpoint Manager", "CoolSys1 Loop Setpoint Manager"], "ADMIN_CLGSETP_SCH"),
]

COUPLED_ARMS = ("bm25", "hierarchical_summary", "nogeom_hvac", "full")
COUNTERS = ("proposals", "new_completions", "prompt_tokens", "cached_tokens",
            "completion_tokens", "reasoning_tokens", "cost_usd")


def parse_json_edits(content, finish_reason):
    """Parse a JSON list of 1-2 edit dicts (or single edit dict) from a stopped completion."""
    if finish_reason != "stop":
        return None
    text = (content or "").strip()
    match = re.fullmatch(r"```[a-zA-Z0-9_-]*\s*\n(.*?)\n```", text, re.S)
    if match:
        text = match.group(1).strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(obj, dict):
        return [obj]
    if isinstance(obj, list) and 1 <= len(obj) <= 2 and all(isinstance(x, dict) for x in obj):
        return obj
    return None


def _load_raw_epjson(work, exe, name, digest):
    from simulation import invoke
    import tempfile
    source = fetch(work, "testfiles", f"RefBldg{name}New2004_Chicago.idf", digest)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        out = Path(tmp)
        invoke(exe, ["--convert-only", "-d", out, source], out)
        return json.loads((out / source.with_suffix(".epJSON").name).read_bytes())


def prepare_coupled(work, exe, spec):
    name, digest, month, targets, wrong = spec
    clean_orig = _load_raw_epjson(work, exe, name, digest)
    golds = {clean_orig[SPM][t][SPM_FIELD] for t in targets}
    if len(golds) != 1:
        raise ValueError(f"Expected shared schedule across {targets}, got {golds}")
    gold = next(iter(golds))
    remaining_peers = [k for k, v in clean_orig[SPM].items() if k not in targets and v.get(SPM_FIELD) == gold]
    if remaining_peers:
        raise ValueError(f"Expected 0 remaining SetpointManager peers for {gold}, found {remaining_peers}")
    if wrong == gold or clean_orig["Schedule:Compact"].get(wrong, {}).get("schedule_type_limits_name", "").lower() != "temperature":
        raise ValueError(f"Invalid replacement schedule {wrong} for {name}")
    broken_orig = copy.deepcopy(clean_orig)
    for t in targets:
        broken_orig[SPM][t][SPM_FIELD] = wrong
    clean, orig_to_anon, _ = anonymize_schedules(clean_orig)
    broken = apply_schedule_map(broken_orig, orig_to_anon)
    oracle = [{"object": t, "field": SPM_FIELD, "schedule": orig_to_anon[gold]} for t in targets]
    return clean, broken, oracle


def _eval_coupled(edits, broken, simulate, refs):
    try:
        candidate = patched_any(broken, edits)
    except ValueError as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": str(exc)}
    try:
        pub = simulate(candidate, 8)
    except InvalidThermostatReference as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": "EnergyPlus rejected this proposal."}
    fb = diagnostics_split(refs[8], pub, include_zone=False)
    try:
        hid = simulate(candidate, 22)
        res = score_multi(refs[22], hid, include_zone=False)
    except InvalidThermostatReference as exc:
        res = {"pass": False, "error": str(exc)}
    return res, fb


def unknown_object_search(broken, simulate, refs, init_res, dmg_hid, max_proposals=3):
    """Deterministic classical search over SetpointManager:Scheduled without subsystem hint."""
    legal = sorted(
        s for s, v in broken.get("Schedule:Compact", {}).items()
        if v.get("schedule_type_limits_name", "").lower() == "temperature"
    )
    peers = Counter(v.get(SPM_FIELD) for v in broken.get(SPM, {}).values())
    candidates = []
    for obj, fields in sorted(broken.get(SPM, {}).items()):
        cur = fields.get(SPM_FIELD)
        for s in legal:
            if s != cur:
                candidates.append((-peers[s], obj, s))
    candidates.sort()
    best_loss = open_loss(init_res, init_res)
    best_res = {**dmg_hid, "action": None}
    proposals = 0
    for _, obj, sched in candidates[:max_proposals]:
        proposals += 1
        edit = [{"object": obj, "field": SPM_FIELD, "schedule": sched}]
        res, fb = _eval_coupled(edit, broken, simulate, refs)
        if "weekday_observed_minus_reference" in fb:
            rvec = fb["weekday_observed_minus_reference"] + fb["weekend_observed_minus_reference"]
            loss = open_loss(rvec, init_res)
            if loss < best_loss:
                best_loss = loss
                best_res = {**res, "action": edit}
        if best_loss == 0:
            break
    return {"proposals": proposals, **best_res}


def unknown_object_search_v2(broken, simulate, refs, init_res, dmg_hid, max_proposals=30):
    """Fair classical search: prioritizes 0-peer orphaned schedules and pairs SetpointManagers sharing a schedule."""
    legal = sorted(
        s for s, v in broken.get("Schedule:Compact", {}).items()
        if v.get("schedule_type_limits_name", "").lower() == "temperature"
    )
    spms = sorted(broken.get(SPM, {}).items())
    # Group SetpointManagers that share the exact same current schedule (coupled loop fault signature).
    by_cur = defaultdict(list)
    spm_counts = Counter(v.get(SPM_FIELD) for _, v in spms)
    dual_counts = Counter(
        v.get(f) for v in broken.get(DUAL, {}).values() for f in (HEAT, COOL) if v.get(f)
    )
    for obj, fields in spms:
        cur = fields.get(SPM_FIELD)
        if cur:
            by_cur[cur].append(obj)

    def orphan_score(sched):
        # Prioritize schedules completely absent from both DualSetpoint and SetpointManager (0 total peers).
        return (spm_counts[sched] + dual_counts[sched], spm_counts[sched], sched)

    candidates = []
    # Coupled 2-edit pairs sharing the same current schedule (e.g., Boiler + Loop or Chiller + Loop).
    for cur, objs in sorted(by_cur.items()):
        if len(objs) == 2:
            for s in sorted(legal, key=orphan_score):
                if s != cur:
                    candidates.append((0, orphan_score(s), [{"object": o, "field": SPM_FIELD, "schedule": s} for o in objs]))
    # Fall back to single-object edits prioritizing orphaned schedules.
    for obj, fields in spms:
        cur = fields.get(SPM_FIELD)
        for s in sorted(legal, key=orphan_score):
            if s != cur:
                candidates.append((1, orphan_score(s), [{"object": obj, "field": SPM_FIELD, "schedule": s}]))

    best_loss = open_loss(init_res, init_res)
    best_res = {**dmg_hid, "action": None}
    pass_at_3 = False
    proposals_to_solve = None
    proposals = 0
    for _, _, edit in candidates[:max_proposals]:
        proposals += 1
        res, fb = _eval_coupled(edit, broken, simulate, refs)
        if res.get("pass") and proposals_to_solve is None:
            proposals_to_solve = proposals
            if proposals <= 3:
                pass_at_3 = True
        if "weekday_observed_minus_reference" in fb:
            rvec = fb["weekday_observed_minus_reference"] + fb["weekend_observed_minus_reference"]
            loss = open_loss(rvec, init_res)
            if loss < best_loss:
                best_loss = loss
                best_res = {**res, "action": edit}
        if res.get("pass") and best_loss == 0:
            break
    return {
        "proposals": proposals,
        "pass_at_3": pass_at_3,
        "proposals_to_solve": proposals_to_solve,
        **best_res,
    }


def run_fair_controls_and_zone_audit(work, exe, weather, out_csv):
    """Run offline Stage-2C fair classical search v2 + all-conditioned-zone RMSE verification on Stage-2C wins."""
    rows = []
    for spec in COUPLED_CASES:
        name, _, month, _, _ = spec
        clean, broken, oracle = prepare_coupled(work, exe, spec)
        refs_all = {d: traces_all_zones(work, exe, weather, clean, month, d) for d in (8, 22)}
        dmg_all_hid = traces_all_zones(work, exe, weather, broken, month, 22)
        dmg_zmax, dmg_zmean, dmg_zworst = max_conditioned_zone_rmse(refs_all[22], dmg_all_hid, clean)
        dmg_hid = score_multi(refs_all[22]["facility"], dmg_all_hid["facility"],
                              include_zone=False, max_zone_rmse_c=dmg_zmax)

        def simulate(model, day):
            return traces_multi(work, exe, weather, model, None, month, day)

        refs_fac = {d: refs_all[d]["facility"] for d in (8, 22)}
        faults_fac = {d: simulate(broken, d) for d in (8, 22)}
        init_fb = diagnostics_split(refs_fac[8], faults_fac[8], include_zone=False)
        init_res = init_fb["weekday_observed_minus_reference"] + init_fb["weekend_observed_minus_reference"]

        v2 = unknown_object_search_v2(broken, simulate, refs_fac, init_res, dmg_hid, max_proposals=30)
        # Verify winning action all-zone RMSE as well as oracle all-zone RMSE.
        ora_all = traces_all_zones(work, exe, weather, patched_any(broken, oracle), month, 22)
        ora_zmax, ora_zmean, ora_zworst = max_conditioned_zone_rmse(refs_all[22], ora_all, clean)
        ora_res = score_multi(refs_all[22]["facility"], ora_all["facility"],
                              include_zone=False, max_zone_rmse_c=ora_zmax)

        rows.append({
            "case": name, "method": "damaged", "pass": dmg_hid["pass"],
            "elec_nrmse": dmg_hid["elec_nrmse"], "gas_nrmse": dmg_hid["gas_nrmse"],
            "max_zone_rmse_c": dmg_zmax, "mean_zone_rmse_c": dmg_zmean, "worst_zone": dmg_zworst,
            "proposals": 0, "pass_at_3": False, "proposals_to_solve": None, "action": "null",
        })
        rows.append({
            "case": name, "method": "oracle_verified", "pass": ora_res["pass"],
            "elec_nrmse": ora_res["elec_nrmse"], "gas_nrmse": ora_res["gas_nrmse"],
            "max_zone_rmse_c": ora_zmax, "mean_zone_rmse_c": ora_zmean, "worst_zone": ora_zworst,
            "proposals": 0, "pass_at_3": True, "proposals_to_solve": 1, "action": json.dumps(oracle),
        })
        v2_zmax = None
        if v2.get("action"):
            v2_all = traces_all_zones(work, exe, weather, patched_any(broken, v2["action"]), month, 22)
            v2_zmax, _, _ = max_conditioned_zone_rmse(refs_all[22], v2_all, clean)
        rows.append({
            "case": name, "method": "classical_search_v2", "pass": bool(v2.get("pass")),
            "elec_nrmse": v2.get("elec_nrmse"), "gas_nrmse": v2.get("gas_nrmse"),
            "max_zone_rmse_c": v2_zmax, "mean_zone_rmse_c": None, "worst_zone": "",
            "proposals": v2.get("proposals"), "pass_at_3": v2.get("pass_at_3"),
            "proposals_to_solve": v2.get("proposals_to_solve"), "action": json.dumps(v2.get("action")),
        })
    fields = list(rows[0].keys())
    with Path(out_csv).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return rows


def run_coupled_case(spec, work, exe, weather, api, arms=COUPLED_ARMS, max_rounds=3, reasoning_effort="high"):
    name, _, month, _, _ = spec
    clean, broken, oracle = prepare_coupled(work, exe, spec)

    def simulate(model, day):
        return traces_multi(work, exe, weather, model, None, month, day)

    refs = {d: simulate(clean, d) for d in (8, 22)}
    faults = {d: simulate(broken, d) for d in (8, 22)}
    dmg_open = score_multi(refs[8], faults[8], include_zone=False)
    dmg_hid = score_multi(refs[22], faults[22], include_zone=False)
    if dmg_open["pass"] or dmg_hid["pass"]:
        raise RuntimeError(f"Coupled fault not observable on {name}: open={dmg_open}, hid={dmg_hid}")

    ora_res, _ = _eval_coupled(oracle, broken, simulate, refs)
    if not ora_res["pass"]:
        raise RuntimeError(f"Oracle failed on {name}: {ora_res}")

    init_fb = diagnostics_split(refs[8], faults[8], include_zone=False)
    init_res = init_fb["weekday_observed_minus_reference"] + init_fb["weekend_observed_minus_reference"]
    search_res = unknown_object_search(broken, simulate, refs, init_res, dmg_hid, max_proposals=max_rounds)

    rows = [
        {"case": name, "method": "damaged", **dmg_hid,
         "open_elec_nrmse": dmg_open["elec_nrmse"], "open_gas_nrmse": dmg_open["gas_nrmse"]},
        {"case": name, "method": "oracle", "action": oracle, **ora_res},
        {"case": name, "method": f"classical_search_r{max_rounds}", **search_res},
    ]
    if api is None:
        return rows

    diag_json = json.dumps(init_fb, separators=(",", ":"))
    for arm in arms:
        evidence = model_context(broken, None, arm)
        head = (
            f"Model records:\n{evidence}\n"
            f"Affected subsystem/objects: UNKNOWN (withheld; diagnose from whole-building electricity & natural gas residuals).\n"
            f"Open-week weekday/weekend errors: {diag_json}"
        )
        messages = [{"role": "system", "content": COUPLED_SYSTEM},
                    {"role": "user", "content": head}]
        best_loss = open_loss(init_res, init_res)
        selected = {"action": None, "selected_round": 0, **dmg_hid}
        totals = Counter()
        for step in range(1, max_rounds + 1):
            label = f"coupled/{name}/{arm}/{reasoning_effort}/{step}"
            record = api.call(label, list(messages), None, reasoning_effort=reasoning_effort)
            edits = parse_json_edits(record["content"], record["finish_reason"])
            if edits is None:
                res, pub = {"pass": False, "error": "Invalid or incomplete JSON"}, {"invalid": "Invalid or incomplete JSON"}
            else:
                res, pub = _eval_coupled(edits, broken, simulate, refs)
            loss = None
            if "weekday_observed_minus_reference" in pub:
                rvec = pub["weekday_observed_minus_reference"] + pub["weekend_observed_minus_reference"]
                loss = open_loss(rvec, init_res)
                if loss < best_loss:
                    best_loss = loss
                    selected = {"action": edits, "selected_round": step, **res}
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
                "case": name, "method": f"{arm}_{step}", "round": step, "reasoning_effort": reasoning_effort,
                "action": edits, "open_loss": loss, **res, **measured,
                "cache_write_tokens": details.get("cache_write_tokens"),
                "completion_id": record.get("completion_id"),
                "payload_sha256": record.get("payload_sha256"),
                "finish_reason": record["finish_reason"],
                "elapsed_s": record["elapsed_s"],
                "usage": usage,
            })
            if best_loss == 0 or step == max_rounds:
                break
            messages.append({"role": "assistant", "content": record["content"] or "[]"})
            messages.append({"role": "user", "content": "Open-week evaluation of your previous proposal: " + json.dumps(pub)})
        rows.append({"case": name, "method": f"{arm}_selected", "reasoning_effort": reasoning_effort,
                     **selected, "open_loss": best_loss, **{k: totals[k] for k in COUNTERS}})
    return rows


def export_coupled(directory, rows, expected):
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
    parser.add_argument("--budget-usd", type=float, default=4.5)
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--arms", nargs="+", choices=COUPLED_ARMS, default=list(COUPLED_ARMS))
    parser.add_argument("--effort", choices=["low", "high", "max"], default="high")
    args = parser.parse_args()
    if not args.energyplus or not math.isfinite(args.budget_usd) or args.budget_usd <= 0:
        parser.error("Provide --energyplus PATH and positive finite budget")
    exe = Path(args.energyplus).resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("EnergyPlus 22.1.0 (ed759b17ee) is required")
    work = args.work.resolve()
    directory = work / "coupled" / args.mode
    directory.mkdir(parents=True, exist_ok=True)
    api = None
    if args.mode == "kimi":
        from kimi_client import MeteredClient
        api = MeteredClient(directory, args.budget_usd)
    weather = fetch(work, "weather", WEATHER, "c48d6ffdc7f64ebd7a1293515ffd6154c6a6dd68")
    rows = []
    for spec in COUPLED_CASES:
        rows.extend(run_coupled_case(spec, work, exe, weather, api, args.arms, args.max_rounds, args.effort))
        summary, totals = export_coupled(directory, rows, len(COUPLED_CASES))
        print(f"{spec[0]} complete", flush=True)
    print(json.dumps({"totals": totals, "methods": summary}, indent=2))


if __name__ == "__main__":
    main()
