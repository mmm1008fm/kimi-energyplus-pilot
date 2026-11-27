"""Benchmark graph-ranked simulator search at two proposals and at exhaustion."""

import argparse
import json
import subprocess
from itertools import islice
from pathlib import Path

from methods import diagnostics, open_loss, ranked_schedule_edits
from simulation import CASES, HEAT, WEATHER, fetch, load_case, patched, save, score, traces


def search_one(case, work, exe, weather, *, prepared=None, max_proposals=None):
    name, _, zone, injected_field, _ = case
    clean, broken, _ = prepared if prepared is not None else load_case(work, exe, case)
    month = 1 if injected_field == HEAT else 7
    def simulate(model, start):
        return traces(work, exe, weather, model, zone, month, start)
    reference = simulate(clean, 8)
    def visible(model):
        return diagnostics(reference, simulate(model, 8))["observed_minus_reference"]
    original = visible(broken)
    best = broken
    best_loss = open_loss(original, original)
    best_patch = None
    history = []
    checkpoints = {}
    candidates = islice(ranked_schedule_edits(broken, zone), max_proposals)
    for attempt, edit in enumerate(candidates, 1):
        candidate = patched(broken, edit)
        try:
            loss = open_loss(visible(candidate), original)
        except RuntimeError as exc:
            if "Fatal" not in str(exc):
                raise
            loss = None
        history.append({"proposal": edit, "open_loss": loss})
        if loss is not None and loss < best_loss:
            best_loss, best, best_patch = loss, candidate, edit
        if attempt == 2 or best_loss == 0:
            checkpoints.setdefault("two_proposals", (best, best_patch, attempt))
        if best_loss == 0:
            break
    checkpoints["search"] = (best, best_patch, len(history))
    checkpoints.setdefault("two_proposals", checkpoints["search"])
    # The held-out simulation first becomes accessible after both choices freeze.
    hidden = simulate(clean, 22)
    results = {arm: {**score(hidden, simulate(m, 22)), "proposal": edit, "queries": count}
               for arm, (m, edit, count) in checkpoints.items()}
    return {"building": name, **results, "history": history}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--energyplus", required=True, type=Path)
    parser.add_argument("--work", default=Path("runs"), type=Path)
    parser.add_argument("--cases", choices=range(5,11), type=int, default=8)
    args = parser.parse_args()
    work, exe = args.work.resolve(), args.energyplus.resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("Expected EnergyPlus 22.1.0 (ed759b17ee)")
    weather = fetch(work, "weather", WEATHER, "c48d6ffdc7f64ebd7a1293515ffd6154c6a6dd68")
    rows = []
    for case in CASES[:args.cases]:
        row = search_one(case, work, exe, weather)
        rows.append(row)
        save(work / "search" / "results.json", {"planned_cases": args.cases, "rows": rows})
        print(json.dumps([row["building"], row["two_proposals"]["pass"],
                          row["search"]["pass"], row["search"]["queries"]]), flush=True)


if __name__ == "__main__":
    main()
