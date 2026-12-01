"""Measure structural search-space growth when affected-zone localization is withheld."""

import argparse
import csv
import shutil
import subprocess
from pathlib import Path

from methods import model_context
from simulation import CASES, DUAL, load_case


FIELDS = (
    "building",
    "zones",
    "thermostats",
    "temp_schedules",
    "known_zone_single_edits",
    "unknown_zone_single_edits",
    "coupled_two_fault_pairs",
    "full_model_chars",
    "nogeom_hvac_chars",
    "graph_context_chars",
)


def audit_case(case, work, exe):
    """Compute structural edit counts and context sizes for one building model."""
    name, _, zone, _, _ = case
    clean, broken, _ = load_case(work, exe, case)
    zones = len(clean.get("Zone", {}))
    thermostats = len(clean.get(DUAL, {}))
    temp_schedules = sum(
        1
        for sched in clean.get("Schedule:Compact", {}).values()
        if sched.get("schedule_type_limits_name", "").casefold() == "temperature"
    )
    k = max(temp_schedules - 1, 0)
    known_single = 2 * k
    unknown_single = thermostats * known_single
    slots = 2 * thermostats
    coupled_pairs = (slots * max(slots - 1, 0) // 2) * k * k
    return {
        "building": name,
        "zones": zones,
        "thermostats": thermostats,
        "temp_schedules": temp_schedules,
        "known_zone_single_edits": known_single,
        "unknown_zone_single_edits": unknown_single,
        "coupled_two_fault_pairs": coupled_pairs,
        "full_model_chars": len(model_context(broken, zone, "full")),
        "nogeom_hvac_chars": len(model_context(broken, zone, "nogeom_hvac")),
        "graph_context_chars": len(model_context(broken, zone, "graph_context")),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--energyplus", default=shutil.which("energyplus"), help="EnergyPlus 22.1.0 executable")
    parser.add_argument("--work", type=Path, default=Path("runs"))
    parser.add_argument("--out", type=Path, default=Path("unknown-zone-complexity.csv"))
    args = parser.parse_args()
    if not args.energyplus:
        parser.error("Provide --energyplus PATH")
    exe = Path(args.energyplus).resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("EnergyPlus 22.1.0 (ed759b17ee) is required")
    work = args.work.resolve()
    rows = [audit_case(case, work, exe) for case in CASES]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    header = " | ".join(FIELDS)
    print(header)
    print("-" * len(header))
    for row in rows:
        print(" | ".join(str(row[f]) for f in FIELDS))


if __name__ == "__main__":
    main()
