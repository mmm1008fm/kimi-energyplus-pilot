"""Measure structural search-space growth and fair BM25 coverage across 12 pinned DOE models."""

import argparse
import csv
import shutil
import subprocess
from pathlib import Path

from methods import anonymize_schedules, model_context
from simulation import CASES, COOL, DUAL, HEAT, SPM, load_case


EXTRA_MODELS = (
    ("Hospital", "28ada18a6711a3fe5c5ea5398ed8e5ddf6ce14df", "OR1_Flr_2", COOL, "Kitchen_CLGSETP_SCH"),
    ("SecondarySchool", "22727391d6527f13b36b3729922d86788c70c92f", "Corner_Class_1_Pod_1_ZN_1_FLR_1", HEAT, "Seasonal-Reset-Supply-Air-Temp-Sch"),
)

FIELDS = (
    "building",
    "zones",
    "thermostats",
    "spm_count",
    "temp_schedules",
    "known_zone_single_edits",
    "unknown_zone_single_edits",
    "coupled_two_fault_pairs",
    "full_model_chars",
    "nogeom_hvac_chars",
    "hierarchical_chars",
    "graph_context_chars",
    "bm25_unknown_zone_temp_sched_coverage",
)


def audit_case(case, work, exe):
    """Compute structural edit counts, context sizes, and unknown-zone BM25 coverage."""
    name, _, zone, _, _ = case
    clean, broken, _ = load_case(work, exe, case)
    zones = len(clean.get("Zone", {}))
    thermostats = len(clean.get(DUAL, {}))
    spm_count = len(clean.get(SPM, {}))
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

    anon, _, anon_to_orig = anonymize_schedules(broken)
    bm25_text = model_context(anon, None, "bm25")
    covered = sum(1 for sched_id in anon_to_orig if f'["Schedule:Compact","{sched_id}"' in bm25_text)
    cov_str = f"{covered}/{len(anon_to_orig)}"

    return {
        "building": name,
        "zones": zones,
        "thermostats": thermostats,
        "spm_count": spm_count,
        "temp_schedules": temp_schedules,
        "known_zone_single_edits": known_single,
        "unknown_zone_single_edits": unknown_single,
        "coupled_two_fault_pairs": coupled_pairs,
        "full_model_chars": len(model_context(broken, zone, "full")),
        "nogeom_hvac_chars": len(model_context(broken, zone, "nogeom_hvac")),
        "hierarchical_chars": len(model_context(broken, zone, "hierarchical_summary")),
        "graph_context_chars": len(model_context(broken, zone, "graph_context")),
        "bm25_unknown_zone_temp_sched_coverage": cov_str,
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
    rows = [audit_case(case, work, exe) for case in (*CASES, *EXTRA_MODELS)]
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
