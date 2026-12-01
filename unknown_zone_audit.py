"""Measure structural search-space growth, context sizes, 50k BM25 coverage across 16 DOE models, and 3-climate observability."""

import argparse
import copy
import csv
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from methods import anonymize_schedules, model_context
from simulation import (CASES, CLIMATES_3, COOL, DOE_MODELS_16, DUAL, HEAT, SPM,
                        fetch, invoke, patched_general, score_multi, traces_multi)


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
    "bm25_24k_temp_sched_coverage",
    "bm25_50k_temp_sched_coverage",
    "fits_1m_context",
)


def _load_clean(work, exe, name, digest):
    source = fetch(work, "testfiles", f"RefBldg{name}New2004_Chicago.idf", digest)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        out = Path(tmp)
        invoke(exe, ["--convert-only", "-d", out, source], out)
        return json.loads((out / source.with_suffix(".epJSON").name).read_bytes())


def audit_model(spec, work, exe):
    """Compute structural edit counts, context sizes, and 24k/50k BM25 coverage for one pinned DOE model."""
    name, digest = spec
    clean = _load_clean(work, exe, name, digest)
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

    anon, _, anon_to_orig = anonymize_schedules(clean)
    bm25_24 = model_context(anon, None, "bm25")
    bm25_50 = model_context(anon, None, "bm25_50k")
    cov_24 = sum(1 for sched_id in anon_to_orig if f'["Schedule:Compact","{sched_id}"' in bm25_24)
    cov_50 = sum(1 for sched_id in anon_to_orig if f'["Schedule:Compact","{sched_id}"' in bm25_50)
    first_zone = next(iter(clean.get("Zone", {})), "None")

    full_chars = len(model_context(clean, None, "full"))
    return {
        "building": name,
        "zones": zones,
        "thermostats": thermostats,
        "spm_count": spm_count,
        "temp_schedules": temp_schedules,
        "known_zone_single_edits": known_single,
        "unknown_zone_single_edits": unknown_single,
        "coupled_two_fault_pairs": coupled_pairs,
        "full_model_chars": full_chars,
        "nogeom_hvac_chars": len(model_context(clean, None, "nogeom_hvac")),
        "hierarchical_chars": len(model_context(clean, None, "hierarchical_summary")),
        "graph_context_chars": len(model_context(clean, first_zone, "graph_context")),
        "bm25_24k_temp_sched_coverage": f"{cov_24}/{len(anon_to_orig)}",
        "bm25_50k_temp_sched_coverage": f"{cov_50}/{len(anon_to_orig)}",
        "fits_1m_context": (full_chars / 3.4) < 950000,
    }


def run_climate_observability(work, exe, out_csv):
    """Screen offline 3-climate observability (Chicago, Phoenix, Miami) on MediumOffice & LargeOffice."""
    mo = _load_clean(work, exe, "MediumOffice", "d9c24120f877e1c4ab562076eab6998b38c523b3")
    lo = _load_clean(work, exe, "LargeOffice", "e261f37053feb859eca1ff7574ab4b9ab1d2c69f")
    specs = [
        ("MediumOffice_RoofEnvelope", mo, 1, [{"class": "BuildingSurface:Detailed", "object": "Building_Roof", "field": "construction_name", "value": "int-walls"}]),
        ("LargeOffice_CoolCoilAvail", lo, 7, [{"class": "Coil:Cooling:Water", "object": "VAV_2_CoolC", "field": "availability_schedule_name", "value": "MinOA_MotorizedDamper_Sched"}]),
        ("LargeOffice_OAEconomizer", lo, 5, [{"class": "Controller:OutdoorAir", "object": "VAV_2_OA_Controller", "field": "economizer_control_type", "value": "NoEconomizer"}]),
    ]
    rows = []
    for cname, wfile, wsha in CLIMATES_3:
        weather = fetch(work, "weather", wfile, wsha)
        for label, clean, month, edits in specs:
            broken = patched_general(clean, edits)
            ref8 = traces_multi(work, exe, weather, clean, None, month, 8)
            brk8 = traces_multi(work, exe, weather, broken, None, month, 8)
            ref22 = traces_multi(work, exe, weather, clean, None, month, 22)
            brk22 = traces_multi(work, exe, weather, broken, None, month, 22)
            s8 = score_multi(ref8, brk8, include_zone=False)
            s22 = score_multi(ref22, brk22, include_zone=False)
            rows.append({
                "climate": cname, "fault": label, "month": month,
                "open_elec_nrmse": round(s8["elec_nrmse"], 5),
                "open_gas_nrmse": round(s8["gas_nrmse"], 5),
                "hid_elec_nrmse": round(s22["elec_nrmse"], 5),
                "hid_gas_nrmse": round(s22["gas_nrmse"], 5),
                "observable": (not s8["pass"]) and (not s22["pass"]),
            })
    fields = list(rows[0].keys())
    with Path(out_csv).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--energyplus", default=shutil.which("energyplus"), help="EnergyPlus 22.1.0 executable")
    parser.add_argument("--work", type=Path, default=Path("runs"))
    parser.add_argument("--out", type=Path, default=Path("unknown-zone-complexity.csv"))
    parser.add_argument("--climate-out", type=Path, default=Path("climate-observability.csv"))
    args = parser.parse_args()
    if not args.energyplus:
        parser.error("Provide --energyplus PATH")
    exe = Path(args.energyplus).resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("EnergyPlus 22.1.0 (ed759b17ee) is required")
    work = args.work.resolve()
    rows = [audit_model(spec, work, exe) for spec in DOE_MODELS_16]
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
    if args.climate_out:
        crows = run_climate_observability(work, exe, args.climate_out)
        print(f"Wrote {len(crows)} 3-climate observability rows to {args.climate_out}")


if __name__ == "__main__":
    main()
