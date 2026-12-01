"""Calibrate reasoning_effort (low, high, max) on LargeOffice hierarchical_summary (7k) and D3 MediumOffice full (77k)."""

import argparse
import csv
import json
import shutil
import subprocess
from pathlib import Path

from coupled_pilot import COUPLED_CASES, prepare_coupled, run_coupled_case
from crossover_pilot import CROSSOVER_CASES, run_crossover_case
from kimi_client import MeteredClient
from simulation import WEATHER, fetch, max_conditioned_zone_rmse, patched_any, traces_all_zones


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--energyplus", default=shutil.which("energyplus"))
    parser.add_argument("--work", type=Path, default=Path("runs"))
    parser.add_argument("--budget-usd", type=float, default=0.60)
    parser.add_argument("--out", type=Path, default=Path("kimi-effort-calibration.csv"))
    args = parser.parse_args()
    exe = Path(args.energyplus).resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("EnergyPlus 22.1.0 (ed759b17ee) is required")
    work = args.work.resolve()
    directory = work / "effort_calibration"
    directory.mkdir(parents=True, exist_ok=True)
    api = MeteredClient(directory, args.budget_usd)
    weather = fetch(work, "weather", WEATHER, "c48d6ffdc7f64ebd7a1293515ffd6154c6a6dd68")
    all_rows = []
    spec = COUPLED_CASES[0]  # LargeOffice coupled 2-fault (7k hierarchical_summary)
    lo_clean, lo_broken, _ = prepare_coupled(work, exe, spec)
    lo_ref_all = traces_all_zones(work, exe, weather, lo_clean, spec[2], 22)
    for effort in ("low", "high", "max"):
        rows = run_coupled_case(
            spec, work, exe, weather, api,
            arms=("hierarchical_summary",), max_rounds=2, reasoning_effort=effort,
        )
        for r in rows:
            if "usage" in r or r["method"] == "hierarchical_summary_selected":
                r["arm"] = "hierarchical_summary"
                if r.get("action") and r.get("max_zone_rmse_c") is None:
                    cand = patched_any(lo_broken, r["action"])
                    cand_all = traces_all_zones(work, exe, weather, cand, spec[2], 22)
                    zmax, _, _ = max_conditioned_zone_rmse(lo_ref_all, cand_all, lo_clean)
                    r["max_zone_rmse_c"] = zmax
                all_rows.append(r)
        print(f"LargeOffice hierarchical_summary effort={effort} complete", flush=True)

    # Long-context D3_MediumOffice_Roof (77k full): reuse existing high call from crossover/kimi if available.
    d3_spec = CROSSOVER_CASES[2]
    crossover_json = work / "crossover" / "kimi" / "results.json"
    existing_d3_high = []
    if crossover_json.exists():
        cdata = json.loads(crossover_json.read_text(encoding="utf-8"))
        existing_d3_high = [
            r for r in cdata.get("rows", [])
            if r.get("case") == d3_spec[0] and r.get("method") in {"full_1", "full_selected"}
        ]
    for effort in ("low", "high", "max"):
        if effort == "high" and existing_d3_high:
            for r in existing_d3_high:
                rcopy = dict(r)
                rcopy["arm"] = "full"
                rcopy["source_note"] = "reused_from_stage2d"
                all_rows.append(rcopy)
            print("D3_MediumOffice_Roof full effort=high reused", flush=True)
            continue
        rows = run_crossover_case(
            d3_spec, work, exe, weather, api,
            arms=("full",), max_rounds=1, reasoning_effort=effort,
        )
        for r in rows:
            if "usage" in r or r["method"] == "full_selected":
                r["arm"] = "full"
                all_rows.append(r)
        print(f"D3_MediumOffice_Roof full effort={effort} complete", flush=True)

    fields = [
        "case", "arm", "method", "reasoning_effort", "round", "pass", "elec_nrmse", "gas_nrmse",
        "max_zone_rmse_c", "proposals", "new_completions", "prompt_tokens", "cached_tokens",
        "completion_tokens", "reasoning_tokens", "cost_usd", "elapsed_s", "finish_reason",
        "completion_id", "payload_sha256", "source_note", "action",
    ]
    with args.out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in all_rows:
            w.writerow({**r, "action": json.dumps(r.get("action"))})
    print(f"Wrote {len(all_rows)} rows to {args.out}")


if __name__ == "__main__":
    main()
