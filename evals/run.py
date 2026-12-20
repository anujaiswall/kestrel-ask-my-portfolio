"""Eval harness: run every eval case on each model and score it against the ground truth.

Expected answers come from ground_truth.py (plain Python over the raw CSVs), never from the
agent. Scoring compares the agent's result rows, not its text, so formatting can't hide a
wrong number.

Usage:  python evals/run.py                         # both models, all cases
        python evals/run.py --models openai/gpt-oss-20b --only brief_total_value
Writes: evals/results.json (every answer, SQL and score) and evals/results.md (tables).
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openai import AuthenticationError  # noqa: E402

import agent  # noqa: E402
import ground_truth  # noqa: E402

MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
TOLERANCE = {"usd": 0.01, "ratio": 1e-6, "count": 1e-6}
OUT_DIR = Path(__file__).resolve().parent


def numbers(row):
    return [v for v in row if isinstance(v, (int, float)) and not isinstance(v, bool)]


def close(value, expected, unit):
    return abs(value - expected) <= TOLERANCE[unit]


def score(expect, result) -> tuple[bool, str]:
    """(passed, reason) for one agent result."""
    kind = expect["type"]
    if kind == "refuse":
        ok = result["status"] == "refused"
        return ok, "" if ok else f"expected a refusal, got {result['status']}: {result['answer']}"
    if result["status"] != "answered":
        return False, f"status {result['status']}: {result['answer']}"

    rows, unit = result["rows"], expect.get("unit", "usd")
    if kind == "number":
        ok = any(close(v, expect["value"], unit) for row in rows for v in numbers(row))
        reason = "" if ok else f"expected {expect['value']}, got {result['answer']!r}"
    elif kind == "by_label":
        missing = [label for label, value in expect["values"].items()
                   if not any(label in row and any(close(v, value, unit) for v in numbers(row)) for row in rows)]
        ok, reason = not missing, f"wrong or missing for {missing}" if missing else ""
    elif kind == "label":
        first = rows[0] if rows else []
        ok = expect["label"] in first and ("value" not in expect
                                           or any(close(v, expect["value"], unit) for v in numbers(first)))
        reason = "" if ok else f"first row {first} is not {expect['label']} / {expect.get('value')}"
    else:
        raise ValueError(f"unknown expect type {kind}")

    words = [w for w in expect.get("explanation_contains", [])
             if w.lower() not in (result["explanation"] or "").lower()]
    if ok and words:
        ok, reason = False, f"explanation does not mention {words}"
    return ok, reason


def run(models, case_ids=None):
    cases = [c for c in ground_truth.eval_cases() if not case_ids or c["id"] in case_ids]
    con = agent.connect()
    results = []
    for model in models:
        print(f"\n== {model} ({len(cases)} cases)")
        for case in cases:
            started = time.perf_counter()
            try:
                r = agent.ask(case["question"], model=model, con=con)
            except AuthenticationError:
                sys.exit("Invalid API key: check LLM_API_KEY in .env")
            except Exception as err:  # API down, timeout, ... -> record and carry on
                r = {"status": "error", "answer": f"{type(err).__name__}: {err}", "explanation": None,
                     "sql": None, "rows": [], "attempts": 0, "latency_s": 0.0, "waited_s": 0.0,
                     "input_tokens": 0, "output_tokens": 0, "cost_usd": None, "warnings": []}
            passed, reason = score(case["expect"], r)
            results.append({"model": model, "id": case["id"], "question": case["question"],
                            "expect": case["expect"], "passed": passed, "reason": reason,
                            "wall_s": time.perf_counter() - started, **{k: r[k] for k in (
                                "status", "answer", "explanation", "sql", "rows", "attempts", "latency_s",
                                "waited_s", "input_tokens", "output_tokens", "cost_usd", "warnings")}})
            cost = f"${r['cost_usd']:.6f}" if r["cost_usd"] is not None else "n/a"
            print(f"{'PASS' if passed else 'FAIL'}  {case['id']:<24} {r['latency_s']:5.2f}s  {cost}"
                  f"  {r['attempts']} att  {reason}")
    return results


def summary(results, models):
    rows = []
    for model in models:
        rs = [r for r in results if r["model"] == model]
        if not rs:
            continue
        costs = [r["cost_usd"] for r in rs if r["cost_usd"] is not None]
        refuse = [r for r in rs if r["expect"]["type"] == "refuse"]
        latencies = sorted(r["latency_s"] for r in rs if r["attempts"]) or [0.0]  # skip calls that errored
        rows.append({
            "model": model,
            "accuracy": sum(r["passed"] for r in rs) / len(rs),
            "passed": f"{sum(r['passed'] for r in rs)}/{len(rs)}",
            "refusals_correct": f"{sum(r['passed'] for r in refuse)}/{len(refuse)}",
            "median_latency_s": statistics.median(latencies),
            "p90_latency_s": latencies[int(0.9 * (len(latencies) - 1))],
            "mean_cost_usd": sum(costs) / len(costs) if costs else None,
            "total_cost_usd": sum(costs) if costs else None,
            "mean_attempts": sum(r["attempts"] for r in rs) / len(rs),
            "waited_s": sum(r["waited_s"] for r in rs),
        })
    return rows


def markdown(results, models, summary_rows) -> str:
    def money(x):
        return "n/a" if x is None else f"${x:.6f}"

    out = ["# Eval results", "",
           "Latency is the time of the successful model calls only (rate-limit waits excluded, shown separately).",
           "Cost is estimated from token counts at Groq's paid list prices; the free tier itself costs $0.", "",
           "## Comparison", "",
           "| Model | Accuracy | Refusals correct | Median latency | p90 latency | Mean cost / question | Total cost | Mean attempts | Rate-limit waits |",
           "|---|---|---|---|---|---|---|---|---|"]
    for s in summary_rows:
        out.append(f"| {s['model']} | {s['accuracy']:.0%} ({s['passed']}) | {s['refusals_correct']} | "
                   f"{s['median_latency_s']:.2f}s | {s['p90_latency_s']:.2f}s | {money(s['mean_cost_usd'])} | "
                   f"{money(s['total_cost_usd'])} | {s['mean_attempts']:.2f} | {s['waited_s']:.0f}s |")
    out += ["", "## Per question", "",
            "| Case | " + " | ".join(models) + " |",
            "|---|" + "---|" * len(models)]
    by_key = {(r["model"], r["id"]): r for r in results}
    for case_id in dict.fromkeys(r["id"] for r in results):
        cells = []
        for m in models:
            r = by_key.get((m, case_id))
            cells.append("–" if r is None else
                         f"{'✅' if r['passed'] else '❌'} {r['latency_s']:.2f}s {money(r['cost_usd'])}")
        out.append(f"| {case_id} | " + " | ".join(cells) + " |")
    failures = [r for r in results if not r["passed"]]
    if failures:
        out += ["", "## Failures", ""]
        out += [f"- **{r['model']} / {r['id']}**: {r['reason']}  \n  SQL: `{(r['sql'] or '').strip()}`"
                for r in failures]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument("--only", nargs="+", help="case ids to run")
    parser.add_argument("--tag", help="suffix for the output files, e.g. prompt_v1")
    args = parser.parse_args()

    results = run(args.models, args.only)
    summary_rows = summary(results, args.models)
    name = f"results_{args.tag}" if args.tag else "results"
    (OUT_DIR / f"{name}.json").write_text(json.dumps({"summary": summary_rows, "results": results}, indent=2) + "\n")
    report = markdown(results, args.models, summary_rows)
    (OUT_DIR / f"{name}.md").write_text(report)
    print("\n" + report.split("## Per question")[0].strip())
    print(f"\nwritten to evals/{name}.json and evals/{name}.md")
