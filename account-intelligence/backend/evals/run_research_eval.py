"""Track A eval: citation coverage, hallucination rate, profile accuracy, signals.

    python -m evals.run_research_eval            # card
    python -m evals.run_research_eval --json     # CI

Targets (§4.7): citation coverage >= 0.90, hallucination rate <= 0.02, profile field
accuracy >= 0.90 against evals/golden_profiles.yaml, and the thin-evidence company
must be BLOCKED (a report that should not exist must not be saved).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.account.company_directory import get_directory  # noqa: E402
from app.account.orchestrator import run_account  # noqa: E402
from app.account.schemas import AccountInput  # noqa: E402
from app.config import get_spec  # noqa: E402
from app.tools import get_registry  # noqa: E402

GOLDEN = Path(__file__).parent / "golden_profiles.yaml"
TARGETS = {"citation_coverage": 0.90, "hallucination_rate": 0.02, "profile_accuracy": 0.90,
           "signal_recall": 0.90}
TENANT = "sandbox-tenant"
MUST_BLOCK = ["Tranquebar Logistics Private Limited"]


def run() -> dict:
    golden = yaml.safe_load(GOLDEN.read_text())["companies"]
    directory = get_directory()
    rows, fields_ok, fields_n, sig_ok, sig_n = [], 0, 0, 0, 0
    coverages, factual, halluc_sentences = [], 0, 0
    for name, gold in golden.items():
        co = directory.find(TENANT, name)
        out = run_account(co, AccountInput(company_id=co.id), TENANT, get_registry(get_spec()))
        r = out.research
        ev = r.eval
        coverages.append(ev.citation_coverage)
        factual += ev.cited_sentences
        halluc_sentences += len(ev.hallucination_flags)
        p = r.profile.model_dump() if r.profile else {}
        misses = []
        for key, want in gold.items():
            if key == "signals":
                got = {s.type for s in r.signals}
                for s in want:
                    sig_n += 1
                    sig_ok += s in got
                    if s not in got:
                        misses.append(f"signal {s}")
                continue
            fields_n += 1
            if key.endswith("_contains"):
                value = str((p.get(key.removesuffix("_contains")) or {}).get("value") or "")
                ok = all(w.lower() in value.lower() for w in want)
            else:
                ok = (p.get(key) or {}).get("value") == want
            fields_ok += ok
            if not ok:
                misses.append(key)
        rows.append({"company": name, "status": r.status, "coverage": ev.citation_coverage,
                     "hallucination_flags": len(ev.hallucination_flags),
                     "confidence": r.report.confidence if r.report else None, "misses": misses})
    blocked_ok = []
    for name in MUST_BLOCK:
        co = directory.find(TENANT, name)
        out = run_account(co, AccountInput(company_id=co.id), TENANT, get_registry(get_spec()))
        blocked_ok.append(out.research.status == "blocked" and out.research.version is None)
    result = {
        "companies": len(rows),
        "saved": sum(r["status"] == "saved" for r in rows),
        "citation_coverage": round(min(coverages), 3) if coverages else 0.0,
        "hallucination_rate": round(halluc_sentences / factual, 3) if factual else 0.0,
        "profile_accuracy": round(fields_ok / fields_n, 3) if fields_n else 0.0,
        "signal_recall": round(sig_ok / sig_n, 3) if sig_n else 0.0,
        "thin_evidence_blocked": all(blocked_ok),
        "targets": TARGETS,
        "rows": rows,
    }
    result["meets_target"] = (
        result["saved"] == result["companies"]
        and result["citation_coverage"] >= TARGETS["citation_coverage"]
        and result["hallucination_rate"] <= TARGETS["hallucination_rate"]
        and result["profile_accuracy"] >= TARGETS["profile_accuracy"]
        and result["signal_recall"] >= TARGETS["signal_recall"]
        and result["thin_evidence_blocked"]
    )
    return result


def card(r: dict) -> str:
    lines = ["", "  TRACK A EVAL — research", "  " + "-" * 58,
             f"  Reports saved          {r['saved']}/{r['companies']}",
             f"  Citation coverage      {r['citation_coverage']:.2f} (min over companies)  target >= 0.90",
             f"  Hallucination rate     {r['hallucination_rate']:.3f}  target <= 0.02",
             f"  Profile accuracy       {r['profile_accuracy']:.2f}  target >= 0.90",
             f"  Signal recall          {r['signal_recall']:.2f}  target >= 0.90",
             f"  Thin evidence blocked  {r['thin_evidence_blocked']}",
             f"  RESULT                 {'PASS' if r['meets_target'] else 'FAIL'}", ""]
    for row in r["rows"]:
        if row["misses"]:
            lines.append(f"    · {row['company']}: missed {', '.join(row['misses'])}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    r = run()
    print(json.dumps(r, indent=2) if ap.parse_args().json else card(r))
    return 0 if r["meets_target"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
