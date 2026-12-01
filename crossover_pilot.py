"""Stage-2D 3-tier crossover pilot: unlisted HVAC controls, envelope/geometry constructions, and all-zone verification."""

import argparse
import copy
import csv
import json
import math
import re
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from methods import (anonymize_model_full, apply_name_map, diagnostics_split,
                     model_context, open_loss)
from simulation import (COOL, DUAL, ECONOMIZER_TYPES, HEAT, SPM, SPM_FIELD,
                        WEATHER, InvalidThermostatReference, fetch, invoke,
                        max_conditioned_zone_rmse, patched_general, save,
                        score_multi, traces_all_zones)

CROSSOVER_SYSTEM = """Repair 1 or 2 incorrect parameter/schedule/construction references in an EnergyPlus model.
Names of Building (BLDG_XX), Schedule:Compact (SCH_XX), Construction (CONSTR_XX), Material and Material:NoMass (MAT_XX)
have been SHA-256 pseudonymized; physical numeric properties (thickness, conductivity, thermal resistance, values) are intact.
The faulty class and object are NOT disclosed; diagnose them from open-week weekday/weekend electricity and natural-gas
residuals and the supplied model evidence. Return strictly a JSON array of 1 or 2 edit objects, each with four string keys:
{"class": "<epJSON_class>", "object": "<object_name>", "field": "<field_name>", "value": "<replacement_value>"}.
Supported classes and fields:
- ThermostatSetpoint:DualSetpoint: heating_setpoint_temperature_schedule_name, cooling_setpoint_temperature_schedule_name
- SetpointManager:Scheduled: schedule_name
- Coil:Cooling:Water: availability_schedule_name
- Fan:VariableVolume: availability_schedule_name
- Controller:OutdoorAir: economizer_control_type, minimum_outdoor_air_schedule_name
- BuildingSurface:Detailed: construction_name
Use only the supplied evidence and return only valid JSON."""

# Four observable cases across three tiers:
# D1: Coil:Cooling:Water (omitted by hierarchical_summary, present in bm25_50k / nogeom_hvac / full)
# D2: Controller:OutdoorAir (omitted by hierarchical_summary, present in bm25_50k / nogeom_hvac / full)
# D3: MediumOffice BuildingSurface:Detailed roof construction (omitted by hierarchical_summary AND nogeom_hvac; present in full)
# D4: LargeOffice BuildingSurface:Detailed roof construction (omitted by hierarchical_summary AND nogeom_hvac; present in full)
CROSSOVER_CASES = [
    ("D1_LargeOffice_CoolCoil", "LargeOffice", "e261f37053feb859eca1ff7574ab4b9ab1d2c69f", 7,
     [{"class": "Coil:Cooling:Water", "object": "VAV_2_CoolC",
       "field": "availability_schedule_name", "value": "MinOA_MotorizedDamper_Sched"}]),
    ("D2_LargeOffice_OAEcon", "LargeOffice", "e261f37053feb859eca1ff7574ab4b9ab1d2c69f", 5,
     [{"class": "Controller:OutdoorAir", "object": "VAV_2_OA_Controller",
       "field": "economizer_control_type", "value": "NoEconomizer"}]),
    ("D3_MediumOffice_Roof", "MediumOffice", "d9c24120f877e1c4ab562076eab6998b38c523b3", 1,
     [{"class": "BuildingSurface:Detailed", "object": "Building_Roof",
       "field": "construction_name", "value": "int-walls"}]),
    ("D4_LargeOffice_Roof", "LargeOffice", "e261f37053feb859eca1ff7574ab4b9ab1d2c69f", 1,
     [{"class": "BuildingSurface:Detailed", "object": "Building_Roof",
       "field": "construction_name", "value": "int-walls"}]),
]

CROSSOVER_ARMS = ("bm25_50k", "hierarchical_summary", "nogeom_hvac", "full")
COUNTERS = ("proposals", "new_completions", "prompt_tokens", "cached_tokens",
            "completion_tokens", "reasoning_tokens", "cost_usd")


def parse_general_edits(content, finish_reason):
    """Parse a JSON array (or single dict) of 1-2 {class, object, field, value} edits."""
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
        obj = [obj]
    if isinstance(obj, list) and 1 <= len(obj) <= 2 and all(isinstance(x, dict) for x in obj):
        return obj
    return None


def _load_raw_epjson(work, exe, building, digest):
    source = fetch(work, "testfiles", f"RefBldg{building}New2004_Chicago.idf", digest)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        out = Path(tmp)
        invoke(exe, ["--convert-only", "-d", out, source], out)
        return json.loads((out / source.with_suffix(".epJSON").name).read_bytes())


def prepare_crossover(work, exe, spec):
    _, building, digest, _, edits = spec
    clean_orig = _load_raw_epjson(work, exe, building, digest)
    broken_orig = copy.deepcopy(clean_orig)
    oracle_orig = []
    for e in edits:
        cls, obj, field, wrong = e["class"], e["object"], e["field"], e["value"]
        gold = clean_orig[cls][obj][field]
        if wrong == gold:
            raise ValueError(f"Fault matches gold value for {cls}.{obj}.{field}")
        broken_orig[cls][obj][field] = wrong
        oracle_orig.append({"class": cls, "object": obj, "field": field, "value": gold})

    clean, orig_to_anon, _ = anonymize_model_full(clean_orig)
    broken = apply_name_map(broken_orig, orig_to_anon)
    oracle = [
        {"class": e["class"], "object": e["object"], "field": e["field"],
         "value": orig_to_anon.get(e["value"], e["value"])}
        for e in oracle_orig
    ]
    return clean_orig, clean, broken, oracle


def _eval_crossover(edits, broken, sim_all, refs_all, ref_model):
    try:
        candidate = patched_general(broken, edits)
    except ValueError as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": str(exc)}
    try:
        pub = sim_all(candidate, 8)["facility"]
    except InvalidThermostatReference as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": "EnergyPlus rejected this proposal."}
    fb = diagnostics_split(refs_all[8]["facility"], pub, include_zone=False)
    try:
        hid_all = sim_all(candidate, 22)
        zmax, zmean, zworst = max_conditioned_zone_rmse(refs_all[22], hid_all, ref_model)
        res = score_multi(refs_all[22]["facility"], hid_all["facility"],
                          include_zone=False, max_zone_rmse_c=zmax)
        res["mean_zone_rmse_c"] = zmean
        res["worst_zone"] = zworst
    except InvalidThermostatReference as exc:
        res = {"pass": False, "error": str(exc)}
    return res, fb


def classical_search_general(broken, sim_all, refs_all, ref_model, init_res, dmg_hid, max_proposals=2, scan_cap=24):
    """Fair peer-outlier & physical-candidate classical search across all 6 Stage-2D classes."""
    schedules = broken.get("Schedule:Compact", {})
    temp_scheds = sorted(s for s, v in schedules.items()
                         if v.get("schedule_type_limits_name", "").lower() == "temperature")
    avail_scheds = sorted(s for s, v in schedules.items()
                          if v.get("schedule_type_limits_name", "").lower() in {"fraction", "on/off", "any number"})
    constructions = sorted(broken.get("Construction", {}))

    candidates = []  # (priority_tier, neg_peer_advantage, cls, obj, field, value)
    # 1. Peer-majority deviation scan on HVAC/control objects
    hvac_specs = [
        ("Coil:Cooling:Water", "availability_schedule_name", avail_scheds),
        ("Fan:VariableVolume", "availability_schedule_name", avail_scheds),
        ("Controller:OutdoorAir", "economizer_control_type", sorted(ECONOMIZER_TYPES)),
        ("Controller:OutdoorAir", "minimum_outdoor_air_schedule_name", avail_scheds),
        (SPM, SPM_FIELD, temp_scheds),
    ]
    for cls, field, domain in hvac_specs:
        members = sorted(broken.get(cls, {}).items())
        if not members:
            continue
        counts = Counter(fields.get(field) for _, fields in members if fields.get(field) is not None)
        for obj, fields in members:
            cur = fields.get(field)
            if cur is None:
                continue
            for val in domain:
                if val == cur:
                    continue
                adv = counts[val] - counts[cur]
                if adv > 0:
                    candidates.append((0, -adv, cls, obj, field, val))

    # 2. Envelope Roof/Wall construction mismatches (single roof or outlier outside construction)
    surfs = sorted(broken.get("BuildingSurface:Detailed", {}).items())
    ext_groups = defaultdict(Counter)
    for _, sf in surfs:
        if sf.get("outside_boundary_condition", "").lower() == "outdoors":
            ext_groups[sf.get("surface_type", "").lower()][sf.get("construction_name")] += 1
    for obj, sf in surfs:
        if sf.get("outside_boundary_condition", "").lower() != "outdoors":
            continue
        stype = sf.get("surface_type", "").lower()
        cur = sf.get("construction_name")
        grp_counts = ext_groups[stype]
        opaque = set(broken.get("Material", {})) | set(broken.get("Material:NoMass", {})) | set(broken.get("Material:AirGap", {}))
        for con in constructions:
            if con == cur:
                continue
            cobj = broken.get("Construction", {}).get(con, {})
            cout = cobj.get("outside_layer")
            if cout and cout not in opaque:
                continue
            adv = grp_counts[con] - grp_counts[cur]
            tier = 1 if stype == "roof" else 2
            candidates.append((tier, -adv, "BuildingSurface:Detailed", obj, "construction_name", con))

    candidates.sort()
    best_loss = open_loss(init_res, init_res)
    best_res = {**dmg_hid, "action": None}
    best_at_budget = None
    proposals_to_solve = None
    proposals = 0
    for _, _, cls, obj, field, val in candidates[:scan_cap]:
        proposals += 1
        edit = [{"class": cls, "object": obj, "field": field, "value": val}]
        res, fb = _eval_crossover(edit, broken, sim_all, refs_all, ref_model)
        if res.get("pass") and proposals_to_solve is None:
            proposals_to_solve = proposals
        if "weekday_observed_minus_reference" in fb:
            rvec = fb["weekday_observed_minus_reference"] + fb["weekend_observed_minus_reference"]
            loss = open_loss(rvec, init_res)
            if loss < best_loss:
                best_loss = loss
                best_res = {**res, "action": edit}
        if proposals == max_proposals:
            best_at_budget = dict(best_res)
        if res.get("pass") and best_loss == 0 and proposals >= max_proposals:
            break
    if best_at_budget is None:
        best_at_budget = dict(best_res)
    return {
        "proposals": min(proposals, max_proposals),
        "scan_proposals": proposals,
        "proposals_to_solve": proposals_to_solve,
        **best_at_budget,
    }


def run_crossover_case(spec, work, exe, weather, api, arms=CROSSOVER_ARMS, max_rounds=2, reasoning_effort="high"):
    case_id, building, digest, month, _ = spec
    clean_orig, clean, broken, oracle = prepare_crossover(work, exe, spec)

    def sim_all(model, day):
        return traces_all_zones(work, exe, weather, model, month, day)

    # Verify anonymization parity on day 8 (must be < 1e-6 NRMSE vs un-anonymized clean).
    orig_ref8 = sim_all(clean_orig, 8)
    refs_all = {d: sim_all(clean, d) for d in (8, 22)}
    parity_z, _, _ = max_conditioned_zone_rmse(orig_ref8, refs_all[8], clean_orig)
    parity = score_multi(orig_ref8["facility"], refs_all[8]["facility"],
                         include_zone=False, max_zone_rmse_c=parity_z)
    if not parity["pass"] or parity["elec_nrmse"] > 1e-5 or parity["gas_nrmse"] > 1e-5:
        raise RuntimeError(f"Anonymization altered physics on {case_id}: {parity}")

    faults_all = {d: sim_all(broken, d) for d in (8, 22)}
    dmg_open_z, _, _ = max_conditioned_zone_rmse(refs_all[8], faults_all[8], clean)
    dmg_hid_z, dmg_hid_zmean, dmg_hid_zworst = max_conditioned_zone_rmse(refs_all[22], faults_all[22], clean)
    dmg_open = score_multi(refs_all[8]["facility"], faults_all[8]["facility"],
                           include_zone=False, max_zone_rmse_c=dmg_open_z)
    dmg_hid = score_multi(refs_all[22]["facility"], faults_all[22]["facility"],
                          include_zone=False, max_zone_rmse_c=dmg_hid_z)
    dmg_hid["mean_zone_rmse_c"] = dmg_hid_zmean
    dmg_hid["worst_zone"] = dmg_hid_zworst
    if dmg_open["pass"] or dmg_hid["pass"]:
        raise RuntimeError(f"Crossover fault not observable on {case_id}: open={dmg_open}, hid={dmg_hid}")

    ora_res, _ = _eval_crossover(oracle, broken, sim_all, refs_all, clean)
    if not ora_res["pass"]:
        raise RuntimeError(f"Oracle failed on {case_id}: {ora_res}")

    init_fb = diagnostics_split(refs_all[8]["facility"], faults_all[8]["facility"], include_zone=False)
    init_res = init_fb["weekday_observed_minus_reference"] + init_fb["weekend_observed_minus_reference"]
    search_res = classical_search_general(broken, sim_all, refs_all, clean, init_res, dmg_hid,
                                          max_proposals=max_rounds, scan_cap=24)

    rows = [
        {"case": case_id, "building": building, "method": "damaged", **dmg_hid,
         "anon_parity_elec_nrmse": parity["elec_nrmse"]},
        {"case": case_id, "building": building, "method": "oracle", "action": oracle, **ora_res},
        {"case": case_id, "building": building, "method": f"classical_search_r{max_rounds}", **search_res},
    ]
    if api is None:
        return rows

    diag_json = json.dumps(init_fb, separators=(",", ":"))
    for arm in arms:
        evidence = model_context(broken, None, arm)
        head = (
            f"Model records:\n{evidence}\n"
            f"Affected class/object: UNKNOWN (diagnose from whole-building weekday/weekend electricity & natural gas residuals).\n"
            f"Open-week weekday/weekend errors: {diag_json}"
        )
        messages = [{"role": "system", "content": CROSSOVER_SYSTEM},
                    {"role": "user", "content": head}]
        best_loss = open_loss(init_res, init_res)
        selected = {"action": None, "selected_round": 0, **dmg_hid}
        totals = Counter()
        for step in range(1, max_rounds + 1):
            label = f"crossover/{case_id}/{arm}/{reasoning_effort}/{step}"
            record = api.call(label, list(messages), None, reasoning_effort=reasoning_effort)
            edits = parse_general_edits(record["content"], record["finish_reason"])
            if edits is None:
                res, pub = {"pass": False, "error": "Invalid or incomplete JSON"}, {"invalid": "Invalid or incomplete JSON"}
            else:
                res, pub = _eval_crossover(edits, broken, sim_all, refs_all, clean)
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
                "case": case_id, "building": building, "method": f"{arm}_{step}", "round": step,
                "reasoning_effort": reasoning_effort, "action": edits, "open_loss": loss, **res, **measured,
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
        rows.append({"case": case_id, "building": building, "method": f"{arm}_selected",
                     "reasoning_effort": reasoning_effort, **selected, "open_loss": best_loss,
                     **{k: totals[k] for k in COUNTERS}})
    return rows


def export_crossover(directory, rows, expected, csv_out=None):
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
    for target in [p for p in (directory / "results.csv", csv_out) if p is not None]:
        with Path(target).open("w", encoding="utf-8", newline="") as f:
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
    parser.add_argument("--budget-usd", type=float, default=2.25)
    parser.add_argument("--max-rounds", type=int, default=2)
    parser.add_argument("--arms", nargs="+", choices=CROSSOVER_ARMS, default=list(CROSSOVER_ARMS))
    parser.add_argument("--effort", choices=["low", "high", "max"], default="high")
    parser.add_argument("--cases", nargs="+", choices=[c[0] for c in CROSSOVER_CASES],
                        default=[c[0] for c in CROSSOVER_CASES])
    parser.add_argument("--csv-out", type=Path, default=None)
    args = parser.parse_args()
    if not args.energyplus or not math.isfinite(args.budget_usd) or args.budget_usd <= 0:
        parser.error("Provide --energyplus PATH and positive finite budget")
    exe = Path(args.energyplus).resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("EnergyPlus 22.1.0 (ed759b17ee) is required")
    work = args.work.resolve()
    directory = work / "crossover" / args.mode
    directory.mkdir(parents=True, exist_ok=True)
    api = None
    if args.mode == "kimi":
        from kimi_client import MeteredClient
        api = MeteredClient(directory, args.budget_usd)
    weather = fetch(work, "weather", WEATHER, "c48d6ffdc7f64ebd7a1293515ffd6154c6a6dd68")
    by_id = {c[0]: c for c in CROSSOVER_CASES}
    selected_specs = [by_id[cid] for cid in args.cases]
    rows = []
    for spec in selected_specs:
        rows.extend(run_crossover_case(spec, work, exe, weather, api, args.arms, args.max_rounds, args.effort))
        summary, totals = export_crossover(directory, rows, len(selected_specs), args.csv_out)
        print(f"{spec[0]} complete", flush=True)
    print(json.dumps({"totals": totals, "methods": summary}, indent=2))


if __name__ == "__main__":
    main()
