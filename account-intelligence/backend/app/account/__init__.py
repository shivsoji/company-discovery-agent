"""Account Intelligence Agent (GrowthOS A2).

  shared crawl (once per company)
        ├── Track A — Research : ingest -> retrieve -> profile -> report -> eval gate -> signals
        └── Track B — Contacts : discover -> validate -> classify titles -> verify -> rules -> suppression
  join: report section 7 from Track B, section 8, persist a new report version

See README.md in this folder.
"""
from . import redaction  # noqa: F401  (installs the PII-redacting log filter on import)
