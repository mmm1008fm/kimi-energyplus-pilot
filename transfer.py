"""Evaluate two fixed development-external building families in two weather regimes."""

import argparse
import csv
import json
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pilot import ARMS, UndetectableFault, run_case
from search_control import search_one
from simulation import COOL, HEAT, WEATHER, fetch, load_case, save


# The manifest was fixed after inspection of field names and before simulations.
# Climate replacement changes the EPW; the source design-day sizing inputs remain fixed.
BUILDINGS = (
    ("Hospital", "RefBldgHospitalNew2004_Chicago.idf", "28ada18a6711a3fe5c5ea5398ed8e5ddf6ce14df",
     "OR1_Flr_2", "OR1_Flr_2 DualSPSched", COOL, "Kitchen_CLGSETP_SCH"),
    ("SwimmingPool", "5ZoneSwimmingPool.idf", "ec2bf4bae092e8ff2cd0503bc91242996ef416e3",
     "SPACE1-1", "DualSetPointPool", HEAT, "Htg-SetP-Sch"),
)
WEATHERS = (
    ("Chicago", WEATHER, "c48d6ffdc7f64ebd7a1293515ffd6154c6a6dd68"),
    ("Phoenix", "USA_AZ_Phoenix-Sky.Harbor.Intl.AP.722780_TMY3.epw", "0d3d11dd50c74bf95704a40abc9370dd40c79e85"),
)


def evaluate(inputs, work, exe, api, arms, replicate):
    (building, source_name, source_digest, zone, target, field, replacement), (climate, weather) = inputs
    label = f"transfer-{building}-{climate}"
    case = label, source_digest, zone, field, replacement
    prepared = load_case(work, exe, case, source_name=source_name, target=target)
    try:
        rows = run_case(case, work, exe, weather, api, arms, replicate, prepared=prepared)
    except UndetectableFault as exc:
        return {"building": building, "climate": climate, "status": "undetectable", "rows": [],
                "open_damaged": exc.open_score, "hidden_damaged": exc.hidden_score}
    classical = search_one(case, work, exe, weather, prepared=prepared, max_proposals=2)
    result = classical["two_proposals"]
    rows.append({"case": label, "method": "two_proposal_search", **result})
    damaged = next(row for row in rows if row["method"] == "damaged")
    return {"building": building, "climate": climate, "status": "evaluated", "rows": rows,
            "open_damaged": {"pass": False, "zone_rmse_c": damaged["open_zone_rmse_c"],
                             "power_nrmse": damaged["open_power_nrmse"]},
            "hidden_damaged": {key: damaged[key] for key in ("pass", "zone_rmse_c", "power_nrmse")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("controls", "kimi"))
    parser.add_argument("--energyplus", required=True, type=Path)
    parser.add_argument("--work", type=Path, default=Path("runs"))
    parser.add_argument("--budget-usd", type=float, default=10)
    parser.add_argument("--replicate", type=int, default=1)
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=list(ARMS))
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=1,
                        help="Parallel cells in simulator-only mode")
    args = parser.parse_args()
    if args.replicate < 1 or not math.isfinite(args.budget_usd) or args.budget_usd <= 0:
        parser.error("Replicate and budget must be positive.")
    if args.mode == "kimi" and args.jobs != 1:
        parser.error("Use one worker for paid runs.")
    exe, work = args.energyplus.resolve(), args.work.resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("Expected EnergyPlus 22.1.0 (ed759b17ee)")
    directory = work / "transfer" / args.mode
    directory.mkdir(parents=True, exist_ok=True)
    api = None
    if args.mode == "kimi":
        from kimi_client import MeteredClient
        api = MeteredClient(directory, args.budget_usd)
    weather = [(label, fetch(work, "weather", filename, digest)) for label, filename, digest in WEATHERS]
    for _, source, digest, *_ in BUILDINGS:
        fetch(work, "testfiles", source, digest)
    inputs = [(building, climate) for building in BUILDINGS for climate in weather]
    methods = ["oracle", "graph", "two_proposal_search"]
    if api is not None:
        methods.extend(f"{arm}_selected" for arm in args.arms)
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as workers:
        cells = workers.map(lambda cell: evaluate(cell, work, exe, api, args.arms, args.replicate), inputs)
        for cell in cells:
            results.append(cell)
            summary = {method: sum(any(row["method"] == method and row["pass"] for row in c["rows"])
                                  for c in results) for method in methods}
            status = {"planned_cells": len(inputs), "completed_cells": len(results),
                      "undetectable": sum(c["status"] == "undetectable" for c in results),
                      "confirmed_recoveries_out_of_all_planned": summary, "cells": results}
            filename = f"results-r{args.replicate}-{'-'.join(args.arms)}.json" if api else "results.json"
            save(directory / filename, status)
            print(json.dumps([cell["building"], cell["climate"], cell["status"], summary]), flush=True)
    with (directory / Path(filename).with_suffix(".csv")).open("w", encoding="utf-8", newline="") as stream:
        fields = ["building", "climate", "status", "open_power_nrmse", "open_zone_rmse_c",
                  "hidden_power_nrmse", "hidden_zone_rmse_c", *methods]
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for cell in results:
            row = {key: cell[key] for key in ("building", "climate", "status")}
            for period in ("open", "hidden"):
                for key in ("power_nrmse", "zone_rmse_c"):
                    row[f"{period}_{key}"] = cell[f"{period}_damaged"][key]
            row.update({r["method"]: r["pass"] for r in cell["rows"] if r["method"] in methods})
            writer.writerow(row)
    if api is not None:
        calls_path = directory / (Path(filename).stem + "-calls.csv")
        export_calls_csv(results, calls_path)


def export_calls_csv(results, out_path):
    """Write per-call telemetry rows for evaluated transfer cells."""
    fields = [
        "building", "climate", "method", "pass", "power_nrmse", "zone_rmse_c",
        "proposals", "prompt_tokens", "cached_tokens", "completion_tokens",
        "reasoning_tokens", "cost_usd", "elapsed_s", "completion_id",
        "payload_sha256", "finish_reason", "action",
    ]
    with Path(out_path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for cell in results:
            for r in cell.get("rows", []):
                if "usage" in r or r.get("method") in ("damaged", "oracle", "graph", "two_proposal_search"):
                    writer.writerow({
                        "building": cell["building"],
                        "climate": cell["climate"],
                        "method": r.get("method"),
                        "pass": r.get("pass"),
                        "power_nrmse": r.get("power_nrmse"),
                        "zone_rmse_c": r.get("zone_rmse_c"),
                        "proposals": r.get("proposals"),
                        "prompt_tokens": r.get("prompt_tokens"),
                        "cached_tokens": r.get("cached_tokens"),
                        "completion_tokens": r.get("completion_tokens"),
                        "reasoning_tokens": r.get("reasoning_tokens"),
                        "cost_usd": r.get("cost_usd"),
                        "elapsed_s": r.get("elapsed_s"),
                        "completion_id": r.get("completion_id"),
                        "payload_sha256": r.get("payload_sha256"),
                        "finish_reason": r.get("finish_reason"),
                        "action": json.dumps(r.get("action")),
                    })


if __name__ == "__main__":
    main()
