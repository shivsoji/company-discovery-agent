"""Write the JSON Schema contract files consumed by downstream agents.

    python -m app.discovery.export_schema          # regenerate
    python -m app.discovery.export_schema --check  # CI: fail if stale
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .schemas import DiscoveryInput, DiscoveryOutput

OUT_DIR = Path(__file__).resolve().parents[2] / "contracts"
FILES = {
    "company_discovery.input.schema.json": DiscoveryInput,
    "company_discovery.output.schema.json": DiscoveryOutput,
}


def render() -> dict[str, str]:
    return {
        name: json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n"
        for name, model in FILES.items()
    }


def main() -> int:
    check = "--check" in sys.argv
    stale = []
    for name, text in render().items():
        path = OUT_DIR / name
        if check:
            if not path.exists() or path.read_text() != text:
                stale.append(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    if stale:
        print("stale contract files: " + ", ".join(stale) + " — run python -m app.discovery.export_schema")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
