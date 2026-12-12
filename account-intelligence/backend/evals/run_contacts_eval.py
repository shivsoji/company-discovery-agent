"""Track B eval: title classification accuracy and verification agreement.

    python -m evals.run_contacts_eval            # card
    python -m evals.run_contacts_eval --json     # CI

Targets (§4.6): title accuracy >= 0.90 (evals/title_cases.yaml), verification
agreement >= 0.95 (evals/verification_cases.yaml), and ZERO Track B prompts that
contain a name, email address or phone number across the golden companies.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.account.company_directory import get_directory  # noqa: E402
from app.account.contacts import titles  # noqa: E402
from app.account.contacts.verify import verify  # noqa: E402
from app.account.crypto import email_hash  # noqa: E402
from app.account.llm_gateway import LLMGateway  # noqa: E402
from app.account.orchestrator import get_store, run_account  # noqa: E402
from app.account.permissions import ScopedStore, ScopedTools  # noqa: E402
from app.account.redaction import EMAIL_RE, PHONE_RE  # noqa: E402
from app.account.schemas import AccountInput  # noqa: E402
from app.account.settings import get_account_cfg  # noqa: E402
from app.config import get_spec  # noqa: E402
from app.tools import get_registry  # noqa: E402

HERE = Path(__file__).parent
TENANT = "sandbox-tenant"
GOLDEN = ["Brightforge Precision Engineering Limited", "Northwind Analytics Ltd",
          "Kaveri Infotech Solutions Private Limited", "Sahyadri Auto Components Private Limited",
          "Merlion Freight Pte. Ltd", "Dune Health Clinics FZ LLC"]


def title_eval() -> dict:
    data = yaml.safe_load((HERE / "title_cases.yaml").read_text())
    roles = get_account_cfg().contacts.target_roles
    gw = LLMGateway(track="contacts", purposes=["contacts.title"], allowed_tiers=["fast"],
                    max_calls=1000, offline_handlers={"contacts.title": titles.offline_title_model})
    ok, misses, by_method = 0, [], {"rules": 0, "llm": 0}
    for case in data["cases"]:
        got = titles.classify(case["title"], gw, roles)
        by_method[got.method] += 1
        if got.target_role == case["role"]:
            ok += 1
        else:
            misses.append({"title": case["title"], "expected": case["role"], "got": got.target_role,
                           "method": got.method})
    n = len(data["cases"])
    return {"cases": n, "accuracy": round(ok / n, 3), "target": data["target_accuracy"],
            "by_method": by_method, "misses": misses}


def verification_eval() -> dict:
    data = yaml.safe_load((HERE / "verification_cases.yaml").read_text())
    cfg = get_account_cfg()
    tools = ScopedTools(get_registry(get_spec()), "contacts", cfg.tracks["contacts"])
    store = ScopedStore(get_store(), "eval-verification", "contacts", cfg.tracks["contacts"])
    ok, misses, mx = 0, [], {}
    for case in data["cases"]:
        status, _ = verify(case["email"], email_hash(case["email"]), tools, store, 0, mx)
        if status == case["expect"]:
            ok += 1
        else:
            misses.append({**case, "got": status})
    n = len(data["cases"])
    return {"cases": n, "agreement": round(ok / n, 3), "target": data["target_agreement"],
            "misses": misses}


def prompt_privacy_eval() -> dict:
    directory = get_directory()
    leaks, prompts = [], 0
    for name in GOLDEN:
        co = directory.find(TENANT, name)
        rec: list = []
        out = run_account(co, AccountInput(company_id=co.id), TENANT, get_registry(get_spec()),
                          recorder=rec)
        names = [c.full_name for c in out.contacts.contacts]
        for r in rec:
            if r.track != "contacts":
                continue
            prompts += 1
            if EMAIL_RE.search(r.prompt) or PHONE_RE.search(r.prompt) or \
                    any(n.lower() in r.prompt.lower() for n in names):
                leaks.append({"company": name, "prompt": r.prompt[:120]})
    return {"track_b_prompts": prompts, "leaks": leaks}


def run() -> dict:
    t, v, p = title_eval(), verification_eval(), prompt_privacy_eval()
    return {"titles": t, "verification": v, "prompt_privacy": p,
            "meets_target": t["accuracy"] >= t["target"] and v["agreement"] >= v["target"]
            and not p["leaks"]}


def card(r: dict) -> str:
    t, v, p = r["titles"], r["verification"], r["prompt_privacy"]
    lines = ["", "  TRACK B EVAL — contacts", "  " + "-" * 58,
             f"  Title accuracy         {t['accuracy']:.1%} ({t['cases']} titles; rules {t['by_method']['rules']},"
             f" model {t['by_method']['llm']})  target {t['target']:.0%}",
             f"  Verification agreement {v['agreement']:.1%} ({v['cases']} addresses)  target {v['target']:.0%}",
             f"  Track B prompts        {p['track_b_prompts']} checked, {len(p['leaks'])} with personal data",
             f"  RESULT                 {'PASS' if r['meets_target'] else 'FAIL'}", ""]
    for m in t["misses"]:
        lines.append(f"    · title {m['title']!r}: expected {m['expected']}, got {m['got']} ({m['method']})")
    for m in v["misses"]:
        lines.append(f"    · verify {m['email']}: expected {m['expect']}, got {m['got']}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    r = run()
    print(json.dumps(r, indent=2) if ap.parse_args().json else card(r))
    return 0 if r["meets_target"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
