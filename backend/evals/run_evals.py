"""Eval harness (foundation component F4).

Produces the Eval Card required at SOP gate D — accuracy, P95 latency, cost per
run, tool success rate and failure modes. Run it before every Friday review:

    python -m evals.run_evals            # prints the card
    python -m evals.run_evals --json     # machine-readable, used by CI

CI fails the build if accuracy is below the target in cases.yaml, so a broken
agent cannot quietly reach the review.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_spec  # noqa: E402
from app.contracts import AgentRequest, AgentResponse  # noqa: E402
from app.graph import run_agent  # noqa: E402

CASES_PATH = Path(__file__).parent / "cases.yaml"

# Indicative gateway pricing, INR per 1K tokens. Update from the gateway report.
_RATE_IN, _RATE_OUT = 0.25, 1.25


def _check(response: AgentResponse, expect: dict[str, Any]) -> tuple[bool, str]:
    if "needs_human" in expect and response.needs_human != expect["needs_human"]:
        return False, (
            f"expected needs_human={expect['needs_human']}, got {response.needs_human}"
        )
    if "cites" in expect:
        cited = {c.doc_id for c in response.citations}
        if not cited & set(expect["cites"]):
            return False, f"expected a citation from {expect['cites']}, cited {sorted(cited) or 'nothing'}"
    if "contains" in expect:
        lowered = response.answer_text.lower()
        missing = [s for s in expect["contains"] if s.lower() not in lowered]
        if missing:
            return False, f"answer missing {missing}"
    return True, ""


def run() -> dict[str, Any]:
    spec = get_spec()
    data = yaml.safe_load(CASES_PATH.read_text())
    cases = data["cases"]
    target = float(data.get("target_accuracy", spec.success_metric.target))

    passed, failures, latencies, tool_rates = 0, [], [], []

    for case in cases:
        started = time.perf_counter()
        response = run_agent(AgentRequest(query=case["query"]), spec)
        latencies.append((time.perf_counter() - started) * 1000)

        raw = response.raw or {}
        tool_rates.append(float(raw.get("tool_success_rate", 1.0)))

        ok, reason = _check(response, case.get("expect", {}))
        if ok:
            passed += 1
        else:
            failures.append({"id": case["id"], "query": case["query"], "reason": reason})

    accuracy = passed / len(cases) if cases else 0.0
    latencies.sort()
    p95 = latencies[max(0, int(len(latencies) * 0.95) - 1)] if latencies else 0.0

    return {
        "agent": spec.name,
        "archetype": spec.archetype,
        "cases": len(cases),
        "passed": passed,
        "accuracy": round(accuracy, 3),
        "target": target,
        "meets_target": accuracy >= target,
        "latency_p95_ms": round(p95, 1),
        "latency_median_ms": round(statistics.median(latencies), 1) if latencies else 0.0,
        "tool_success_rate": round(sum(tool_rates) / len(tool_rates), 3) if tool_rates else 1.0,
        "cost_per_run_inr": None,  # populate from the gateway usage report
        "failures": failures,
    }


def card(result: dict[str, Any]) -> str:
    status = "PASS" if result["meets_target"] else "FAIL"
    lines = [
        "",
        f"  EVAL CARD — {result['agent']} ({result['archetype']})",
        "  " + "-" * 58,
        f"  Task accuracy        {result['accuracy']:.1%}  "
        f"({result['passed']}/{result['cases']})   target {result['target']:.0%}  [{status}]",
        f"  Latency P95          {result['latency_p95_ms']} ms"
        f"   (median {result['latency_median_ms']} ms)",
        f"  Tool success rate    {result['tool_success_rate']:.1%}",
        f"  Cost per run         {result['cost_per_run_inr'] or 'from gateway usage report'}",
        "",
    ]
    if result["failures"]:
        lines.append("  Failure modes")
        for failure in result["failures"][:5]:
            lines.append(f"    · {failure['id']}: {failure['reason']}")
            lines.append(f"        \"{failure['query'][:64]}\"")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    result = run()
    print(json.dumps(result, indent=2) if args.json else card(result))
    return 0 if result["meets_target"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
