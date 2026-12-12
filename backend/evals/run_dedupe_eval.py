"""Dedupe golden-set evaluation (§3.8: precision >= 0.97, recall >= 0.9).

    python -m evals.run_dedupe_eval          # prints the card
    python -m evals.run_dedupe_eval --json   # machine-readable

A pair counts as predicted-same only on an automatic MERGE. A REVIEW decision
counts as not-merged: it is safe (a person decides) but it costs recall.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.discovery.dedupe import Simple, decide
from app.discovery.normalise import clean_domain
from app.discovery.settings import get_discovery_cfg

PAIRS = Path(__file__).parent / "dedupe_pairs.yaml"
TARGET_PRECISION, TARGET_RECALL = 0.97, 0.90


def run() -> dict:
    cfg = get_discovery_cfg().dedupe
    tp = fp = fn = tn = review = 0
    errors = []
    for i, pair in enumerate(yaml.safe_load(PAIRS.read_text())["pairs"]):
        a = Simple(pair["a"]["name"], clean_domain(pair["a"]["domain"]), pair["a"]["country"])
        b = Simple(pair["b"]["name"], clean_domain(pair["b"]["domain"]), pair["b"]["country"])
        decision, _sim, reason = decide(a, b, cfg.merge_at, cfg.review_from)
        review += decision == "review"
        merged = decision == "merge"
        if merged and pair["same"]:
            tp += 1
        elif merged:
            fp += 1
            errors.append({"pair": i, "kind": "false merge", "note": pair.get("note"), "reason": reason})
        elif pair["same"]:
            fn += 1
            errors.append({"pair": i, "kind": f"missed ({decision})", "note": pair.get("note"),
                           "reason": reason})
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {
        "pairs": tp + fp + fn + tn, "tp": tp, "fp": fp, "fn": fn, "tn": tn, "review": review,
        "precision": round(precision, 3), "recall": round(recall, 3),
        "meets_target": precision >= TARGET_PRECISION and recall >= TARGET_RECALL,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    result = run()
    if parser.parse_args().json:
        print(json.dumps(result, indent=2))
    else:
        status = "PASS" if result["meets_target"] else "FAIL"
        print(f"\n  DEDUPE GOLDEN SET — {result['pairs']} pairs  [{status}]")
        print(f"  Precision {result['precision']:.3f} (target {TARGET_PRECISION})"
              f"   Recall {result['recall']:.3f} (target {TARGET_RECALL})"
              f"   Sent to review {result['review']}")
        for err in result["errors"]:
            print(f"    · pair {err['pair']}: {err['kind']} — {err['note']} ({err['reason']})")
        print()
    return 0 if result["meets_target"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
