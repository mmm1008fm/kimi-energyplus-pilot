"""Calibrate reasoning_effort (low, high, max) on LargeOffice coupled two-fault diagnosis."""

import argparse
import csv
import json
import shutil
import subprocess
from pathlib import Path

from coupled_pilot import COUPLED_CASES, run_coupled_case
from kimi_client import MeteredClient
from simulation import WEATHER, fetch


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
    spec = COUPLED_CASES[0]  # LargeOffice coupled 2-fault
    all_rows = []
    for effort in ("low", "high", "max"):
        rows = run_coupled_case(
            spec, work, exe, weather, api,
            arms=("hierarchical_summary",), max_rounds=2, reasoning_effort=effort,
        )
        for r in rows:
            if "usage" in r or r["method"] == "hierarchical_summary_selected":
                all_rows.append(r)
        print(f"effort={effort} complete", flush=True)
    fields = [
        "case", "method", "reasoning_effort", "round", "pass", "elec_nrmse", "gas_nrmse",
        "proposals", "prompt_tokens", "cached_tokens", "completion_tokens",
        "reasoning_tokens", "cost_usd", "elapsed_s", "finish_reason", "completion_id", "action",
    ]
    with args.out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in all_rows:
            w.writerow({**r, "action": json.dumps(r.get("action"))})
    print(f"Wrote {len(all_rows)} rows to {args.out}")


if __name__ == "__main__":
    main()
