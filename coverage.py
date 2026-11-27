"""Measure retrieved evidence on corrupted buildings without calling a model."""

import argparse
import csv
import json
import subprocess
from pathlib import Path

from methods import model_context
from simulation import CASES, DUAL, load_case


def measure(case, model, oracle):
    # The evidence builder receives only the corrupted model and observed zone.
    # Oracle values are used exclusively to score the resulting strings offline.
    name, _, zone, _, _ = case
    target = oracle["object"]
    schedule = oracle["schedule"]
    thermostat_record = [DUAL, target, model[DUAL][target]]
    schedule_record = ["Schedule:Compact", schedule, model["Schedule:Compact"][schedule]]
    target_text = json.dumps(thermostat_record, separators=(",", ":"))
    schedule_text = json.dumps(schedule_record, separators=(",", ":"))
    for arm in ("bm25", "graph_context", "full"):
        evidence = model_context(model, zone, arm)
        yield {
            "building": name,
            "arm": arm,
            "evidence_characters": len(evidence),
            "complete_target_thermostat": target_text in evidence,
            "reference_schedule_name_present": json.dumps(schedule) in evidence,
            "complete_reference_schedule_definition": schedule_text in evidence,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--energyplus", type=Path, required=True)
    parser.add_argument("--work", type=Path, default=Path("runs"))
    parser.add_argument("--cases", type=int, choices=range(5, 11), default=10)
    parser.add_argument("--output", type=Path, default=Path("runs/coverage.csv"))
    args = parser.parse_args()
    exe = args.energyplus.resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("Expected EnergyPlus 22.1.0 (ed759b17ee)")
    rows = []
    for case in CASES[:args.cases]:
        _, broken, oracle = load_case(args.work.resolve(), exe, case)
        rows.extend(measure(case, broken, oracle))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
