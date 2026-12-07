"""Run all cases against a live model and report deterministic metrics.

Usage:
  python -m evals.run_evals                     all cases, one trial each
  python -m evals.run_evals case_id other_id    only those cases
  EVAL_TRIALS=3 python -m evals.run_evals       repeat every case 3 times (LLM output varies run to run)
"""
import json
import os
import sys
import time
from pathlib import Path

from assistant.agent import OrderingAgent
from assistant.catalog import Catalog
from assistant.config import settings
from assistant.llm import LLMError
from assistant.tools import ConfirmingToolRunner
from evals.scoring import evaluate_case

CASES = Path(os.environ.get("EVAL_CASES") or Path(__file__).with_name("cases.jsonl"))


def run_case(case: dict) -> dict:
    runner = ConfirmingToolRunner(Catalog(settings.catalog_path), channel=case.get("channel", "cli"))
    agent = OrderingAgent(runner)
    t0, replies = time.time(), []
    for turn in case["turns"]:
        replies.append(agent.reply(turn).text)
    return {"replies": replies, "tool_calls": runner.calls, "handoffs": runner.handoffs,
            "latency_s": round(time.time() - t0, 2), "usage": agent.usage}


def main():
    cases = [json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip()]
    only = set(sys.argv[1:])
    if only:
        cases = [c for c in cases if c["id"] in only]
    trials = int(os.environ.get("EVAL_TRIALS", "1"))
    delay = float(os.environ.get("EVAL_DELAY_S", "3"))
    runs, results = [], []
    for case in cases:
        outcomes = []
        for t in range(trials):
            try:
                res = run_case(case)
            except LLMError as exc:
                sys.exit(f"API error on case {case['id']}: {exc}")
            time.sleep(delay)
            ev = evaluate_case(case, res)
            outcomes.append((ev, res))
            runs.append((ev, res))
            results.append({**ev, "trial": t + 1, "replies": res["replies"],
                            "tools_called": [c["name"] for c in res["tool_calls"]],
                            "handoffs": res["handoffs"], "latency_s": res["latency_s"],
                            "usage": res["usage"]})
        k = sum(ev["passed"] for ev, _ in outcomes)
        label = "PASS " if k == trials else ("FLAKY" if k else "FAIL ")
        print(f"{label} {k}/{trials}  {case['id']}")
        for ev, res in outcomes:
            if not ev["passed"]:
                failed = [n for n, v in ev["checks"].items() if not v]
                print("      failed:", failed, "| tools:", [c["name"] for c in res["tool_calls"]],
                      "| handoffs:", len(res["handoffs"]))
                for r in res["replies"]:
                    print("      BOT:", r.replace("\n", " ")[:400])
                break  # show only the first failing trial
    n = len(runs)
    passed = sum(ev["passed"] for ev, _ in runs)
    hallu = sum(bool(ev["ungrounded_prices"]) for ev, _ in runs)
    print(f"\nProvider/model: {settings.provider} / {settings.model}  | trials per case: {trials}")
    print(f"Pass rate: {passed}/{n} ({100 * passed / n:.0f}%)")
    print(f"Runs with ungrounded prices: {hallu}/{n}")
    print(f"Mean latency: {sum(r['latency_s'] for _, r in runs) / n:.1f}s")
    print(f"Mean tokens/run: {sum(sum(r['usage'].values()) for _, r in runs) / n:.0f}")
    out = Path(__file__).with_name("results")
    out.mkdir(exist_ok=True)
    (out / "latest.json").write_text(json.dumps(
        {"provider": settings.provider, "model": settings.model, "trials": trials, "cases": results},
        ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
