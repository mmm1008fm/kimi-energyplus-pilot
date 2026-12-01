"""Run simulator controls or the paired Kimi experiment."""

import argparse
import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from methods import SYSTEM, diagnostics, graph_patch, model_context, open_loss
from simulation import (CASES, HEAT, WEATHER, InvalidThermostatReference, fetch, load_case,
                        patched, save, score, traces)

ARMS = ("bm25", "graph_context", "full")
POLICY_COUNTERS = ("proposals", "open_evaluations", "open_simulations_executed",
                   "hidden_evaluations", "hidden_simulations_executed", "new_completions",
                   "prompt_tokens", "completion_tokens", "cost_usd", "incremental_cost_usd")


def parse_json_action(content, finish_reason):
    """Parse a JSON repair dict from a completed model response."""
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
    return obj if isinstance(obj, dict) else None


def evaluate_patch(action, broken, simulate, references):
    try:
        candidate = patched(broken, action)
    except ValueError as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": str(exc)}
    try:
        public = simulate(candidate, 8)
    except InvalidThermostatReference as exc:
        return {"pass": False, "error": str(exc)}, {"invalid": "EnergyPlus rejected this proposal."}
    feedback = diagnostics(references[8], public)
    try:
        result = score(references[22], simulate(candidate, 22))
    except InvalidThermostatReference as exc:
        result = {"pass": False, "error": str(exc)}
    return result, feedback


class UndetectableFault(RuntimeError):
    """The injected fault is within tolerance during at least one required week."""

    def __init__(self, name, open_score, hidden_score):
        super().__init__(f"Undetectable fault in {name}")
        self.open_score = open_score
        self.hidden_score = hidden_score


def run_case(case, work, exe, weather, api, arms=ARMS, replicate=1, *, prepared=None):
    name, _, zone, field, _ = case
    clean, broken, oracle = prepared if prepared is not None else load_case(work, exe, case)
    counts = Counter()
    def simulate(model, day):
        period = "open" if day == 8 else "hidden"
        def observe(cache_hit):
            counts[f"{period}_evaluations"] += 1
            counts[f"{period}_simulations_executed"] += int(not cache_hit)
        return traces(work, exe, weather, model, zone, 1 if field == HEAT else 7, day, on_lookup=observe)
    refs = {day: simulate(clean, day) for day in (8, 22)}
    faults = {day: simulate(broken, day) for day in refs}
    damaged = score(refs[22], faults[22])
    damaged_open = score(refs[8], faults[8])
    if damaged["pass"] or damaged_open["pass"]:
        raise UndetectableFault(name, damaged_open, damaged)
    rows = [{"case": name, "method": "damaged", **damaged, "open_power_nrmse": damaged_open["power_nrmse"],
             "open_zone_rmse_c": damaged_open["zone_rmse_c"]}]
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
    for arm in arms:
        evidence = model_context(broken, zone, arm)
        prompt = f"Model records:\n{evidence}\nAffected zone: {zone}\nOpen-week errors: {diagnostic}"
        best_loss = open_loss(initial_residuals, initial_residuals)
        selected = {"action": None, "selected_step": 0, **damaged}
        totals = Counter()
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": prompt}]
        for step in (1, 2):
            label = f"{name}/{arm}/{step}"
            if replicate != 1:
                label = f"replicate-{replicate}/{label}"
            record = api.call(label, list(messages), (12000 if step == 1 else 16000) if arm != "full" else None)
            action = parse_json_action(record["content"], record["finish_reason"])
            counts.clear()
            if action is None:
                result, public = {"pass": False, "error": "Invalid or incomplete JSON"}, {"invalid": "Invalid or incomplete JSON"}
            else:
                result, public = evaluate_patch(action, broken, simulate, refs)
            usage = record["usage"]
            loss = None
            if "observed_minus_reference" in public:
                loss = open_loss(public["observed_minus_reference"], initial_residuals)
                if loss < best_loss:
                    best_loss = loss
                    selected = {"action": action, "selected_step": step, **result}
            details = usage.get("prompt_tokens_details") or {}
            new_completion = not record.get("replayed", False)
            measured = {"proposals": 1, "new_completions": int(new_completion),
                        "prompt_tokens": usage["prompt_tokens"], "completion_tokens": usage["completion_tokens"],
                        "cost_usd": record["cost_usd"], "incremental_cost_usd": record["cost_usd"] if new_completion else 0,
                        **counts}
            totals.update(measured)
            rows.append({"case": name, "replicate": replicate, "method": f"{arm}_{step}", "action": action,
                         "open_loss": loss, **result,
                         **{k: measured.get(k, 0) for k in POLICY_COUNTERS},
                         "request_id": record.get("request_id"), "completion_id": record.get("completion_id"),
                         "created_unix": record.get("created_unix"), "payload_sha256": record.get("payload_sha256"),
                         "model": record["model"],
                         "reasoning_tokens": record.get("reasoning_tokens"),
                         "cached_tokens": details.get("cached_tokens"), "cache_write_tokens": details.get("cache_write_tokens"),
                         "usage": usage, "finish_reason": record["finish_reason"],
                         "elapsed_s": record["elapsed_s"]})
            if best_loss == 0 or step == 2:
                break
            messages.append({"role": "assistant", "content": record["content"] or "{}"})
            messages.append({"role": "user", "content": "Open-week evaluation of your previous proposal: " + json.dumps(public)})
        rows.append({"case": name, "method": f"{arm}_selected", "replicate": replicate, **selected,
                     "open_loss": best_loss, **{key: totals[key] for key in POLICY_COUNTERS}})
    return rows


def report(directory, rows, expected):
    methods = defaultdict(list)
    for row in rows:
        methods[row["method"]].append(row)
    summary = {name: {"cases": len(group), "passed": sum(r["pass"] for r in group),
                      "pass_fraction": sum(r["pass"] for r in group)/len(group),
                      **{key: sum(r.get(key, 0) for r in group) for key in POLICY_COUNTERS}}
               for name, group in methods.items()}
    attempts = [r for r in rows if "usage" in r]
    save(directory / "results.json", {"planned_cases": expected, "completed_cases": len(methods["oracle"]),
                                      "experiment_totals": {k: sum(r.get(k, 0) for r in attempts) for k in POLICY_COUNTERS},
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
    parser.add_argument("--start-case", type=int, choices=range(1,11), default=1)
    parser.add_argument("--budget-usd", type=float, default=10)
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=ARMS)
    parser.add_argument("--replicate", type=int, default=1, help="Independent generation index; resumes the same index")
    args = parser.parse_args()
    if not args.energyplus or not math.isfinite(args.budget_usd) or args.budget_usd <= 0:
        parser.error("Provide --energyplus PATH and a positive finite budget")
    if args.start_case > args.cases or args.replicate < 1 or len(set(args.arms)) != len(args.arms):
        parser.error("Invalid case range, replicate, or arms")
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
        if args.replicate != 1:
            directory = directory / f"replicate-{args.replicate}"
            directory.mkdir(exist_ok=True)
        if args.start_case != 1:
            directory = directory / f"slice-{args.start_case}-{args.cases}"
            directory.mkdir(exist_ok=True)
    weather = fetch(work, "weather", WEATHER, "c48d6ffdc7f64ebd7a1293515ffd6154c6a6dd68")
    rows = []
    for case in CASES[args.start_case - 1 : args.cases]:
        rows.extend(run_case(case, work, exe, weather, api, args.arms, args.replicate))
        summary = report(directory, rows, args.cases - args.start_case + 1)
        print(f"{case[0]} complete", flush=True)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
