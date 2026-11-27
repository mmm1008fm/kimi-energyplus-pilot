"""Run simulator controls or the paired Kimi experiment."""

import argparse
import csv
import io
import json
import math
import os
import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

from methods import SYSTEM, diagnostics, graph_patch, model_context, open_loss
from simulation import CASES, HEAT, WEATHER, fetch, load_case, patched, save, score, traces


def evaluate_patch(action, broken, simulate, references):
    try:
        candidate = patched(broken, action)
    except ValueError as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": str(exc)}
    try:
        public = simulate(candidate, 8)
    except RuntimeError as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": "EnergyPlus rejected this proposal."}
    feedback = diagnostics(references[8], public)
    try:
        result = score(references[22], simulate(candidate, 22))
    except RuntimeError as exc:
        result = {"pass": False, "error": str(exc)}
    return result, feedback


def run_case(case, work, exe, weather, api):
    name, _, zone, field, _ = case
    clean, broken, oracle = load_case(work, exe, case)
    def simulate(model, day):
        return traces(work, exe, weather, model, zone, 1 if field == HEAT else 7, day)
    refs = {day: simulate(clean, day) for day in (8, 22)}
    faults = {day: simulate(broken, day) for day in refs}
    damaged = score(refs[22], faults[22])
    if damaged["pass"] or score(refs[8], faults[8])["pass"]:
        raise RuntimeError(f"Undetectable fault in {name}")
    rows = [{"case": name, "method": "damaged", **damaged}]
    for method, action in [("oracle", oracle), ("graph", graph_patch(broken, zone))]:
        result, _ = evaluate_patch(action, broken, simulate, refs)
        rows.append({"case": name, "method": method, "action": action, **result})
    if not rows[1]["pass"]:
        raise RuntimeError(f"Oracle did not recover {name}")
    if api is None:
        return rows
    initial_feedback = diagnostics(refs[8], faults[8])
    diagnostic = json.dumps(initial_feedback, separators=(",", ":"))
    initial_residuals = initial_feedback["observed_minus_reference"]
    for arm in ("bm25", "full"):
        evidence = model_context(broken, zone, arm)
        prompt = f"Affected zone: {zone}\nOpen-week errors: {diagnostic}\nModel records:\n{evidence}"
        feedback = ""
        best_loss = open_loss(initial_residuals, initial_residuals)
        selected = {"action": None, "selected_step": 0, **damaged}
        for step in (1, 2):
            messages = [{"role": "system", "content": SYSTEM},
                        {"role": "user", "content": prompt + feedback}]
            record = api.call(f"{name}/{arm}/{step}", messages,
                              (12000 if step == 1 else 16000) if arm == "bm25" else None)
            content = record["content"].strip()
            action = None
            try:
                if record["finish_reason"] != "stop":
                    raise ValueError("Incomplete generation")
                if content.startswith("```json") and content.endswith("```"):
                    content = content[7:-3].strip()
                action = json.loads(content)
                result, public = evaluate_patch(action, broken, simulate, refs)
            except ValueError:
                result, public = {"pass": False, "error": "Invalid or incomplete JSON"}, {"invalid": "Invalid or incomplete JSON"}
            usage = record["usage"]
            if "observed_minus_reference" in public:
                loss = open_loss(public["observed_minus_reference"], initial_residuals)
                if loss < best_loss:
                    best_loss = loss
                    selected = {"action": action, "selected_step": step, **result}
            details = usage.get("prompt_tokens_details") or {}
            rows.append({"case": name, "method": f"{arm}_{step}", "action": action, **result,
                         "request_id": record["request_id"], "model": record["model"],
                         "prompt_tokens": usage["prompt_tokens"], "completion_tokens": usage["completion_tokens"],
                         "cached_tokens": details.get("cached_tokens"), "cache_write_tokens": details.get("cache_write_tokens"),
                         "usage": usage, "finish_reason": record["finish_reason"],
                         "cost_usd": record["cost_usd"], "elapsed_s": record["elapsed_s"]})
            # Independent single-turn repair prompts contain only the previous proposal and public diagnostics.
            feedback = "\nPrevious proposal: " + json.dumps(action) + "\nOpen-week evaluation: " + json.dumps(public)
        rows.append({"case": name, "method": f"{arm}_selected", **selected})
    return rows


def report(directory, rows, expected):
    methods = defaultdict(list)
    for row in rows:
        methods[row["method"]].append(row)
    summary = {name: {"cases": len(group), "passed": sum(r["pass"] for r in group),
                      "pass_fraction": sum(r["pass"] for r in group)/len(group),
                      "prompt_tokens": sum(r.get("prompt_tokens", 0) for r in group),
                      "completion_tokens": sum(r.get("completion_tokens", 0) for r in group),
                      "cost_usd": sum(r.get("cost_usd", 0) for r in group)}
               for name, group in methods.items()}
    save(directory / "results.json", {"planned_cases": expected, "completed_cases": len(methods["oracle"]),
                                      "methods": summary, "rows": rows})
    fields = list(dict.fromkeys(k for r in rows for k in r if k != "usage"))
    data = io.StringIO(newline="")
    writer = csv.DictWriter(data, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({**row, "action": json.dumps(row.get("action"))})
    with tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8", newline="") as f:
        f.write(data.getvalue())
    os.replace(f.name, directory / "results.csv")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["controls", "kimi"])
    parser.add_argument("--energyplus", default=shutil.which("energyplus"), help="EnergyPlus 22.1.0 executable")
    parser.add_argument("--work", type=Path, default=Path("runs"))
    parser.add_argument("--cases", type=int, choices=range(5,11), default=8)
    parser.add_argument("--budget-usd", type=float, default=10)
    args = parser.parse_args()
    if not args.energyplus or not math.isfinite(args.budget_usd) or args.budget_usd <= 0:
        parser.error("Provide --energyplus PATH and a positive finite budget")
    exe = Path(args.energyplus).resolve()
    if "22.1.0-ed759b17ee" not in subprocess.check_output([str(exe), "--version"], text=True):
        parser.error("EnergyPlus 22.1.0 (ed759b17ee) is required")
    work = args.work.resolve()
    directory = work / args.mode
    directory.mkdir(parents=True, exist_ok=True)
    api = None
    if args.mode == "kimi":
        from kimi_client import MeteredClient
        api = MeteredClient(directory, args.budget_usd)
    weather = fetch(work, "weather", WEATHER, "c48d6ffdc7f64ebd7a1293515ffd6154c6a6dd68")
    rows = []
    for case in CASES[:args.cases]:
        rows.extend(run_case(case, work, exe, weather, api))
        summary = report(directory, rows, args.cases)
        print(f"{case[0]} complete", flush=True)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
