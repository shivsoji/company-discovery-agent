"""Discovery job runner (§3.6 weeks 4–6).

Two stages, so the LangGraph nodes stay small and each stage is testable:

  collect()  licence check -> idempotency lookup -> plan -> call connectors
             (through the ToolRegistry, so tool success is measured)
  resolve()  normalise -> dedupe -> match existing -> merge + confidence
             -> filter by ICP -> write companies + provenance + events in ONE
             transaction -> job summary

Re-running a job with the same idempotency key replays the stored result and
writes nothing. Re-running the same search under a new key matches every
record to the existing company, so it writes zero new rows too.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from . import planner
from .confidence import SourceValues, merge
from .dedupe import cluster, decide
from .normalise import NormRecord, name_key, normalise
from .schemas import (
    Company,
    CompanySource,
    DiscoveryInput,
    DiscoveryOutput,
    DiscoveryStats,
    ICPCriteria,
    RawRecord,
    ReviewItem,
)
from .settings import DiscoveryCfg, get_discovery_cfg, get_discovery_env
from .store import TenantStore, connect

# registry.call(name, **kwargs) -> object with .ok, .result, .error
ToolCaller = Callable[..., Any]


def make_idempotency_key(
    tenant_id: str, criteria: ICPCriteria, sources: list[str], max_results: int, version: str
) -> str:
    payload = json.dumps(
        {"t": tenant_id, "c": criteria.model_dump(), "s": sorted(sources), "m": max_results, "v": version},
        sort_keys=True,
    )
    return "auto-" + hashlib.sha256(payload.encode()).hexdigest()[:32]


def open_store(tenant_id: str) -> TenantStore:
    return TenantStore(connect(get_discovery_env().discovery_db_path), tenant_id)


# --- stage 1: collect ---------------------------------------------------------------
@dataclass
class Collected:
    tenant_id: str
    inp: DiscoveryInput
    job_id: str
    plan: dict[str, list[str]]
    records: list[RawRecord] = field(default_factory=list)
    errors_by_source: dict[str, str] = field(default_factory=dict)
    replay: DiscoveryOutput | None = None


def collect(
    inp: DiscoveryInput,
    tenant_id: str,
    call_tool: ToolCaller,
    cfg: DiscoveryCfg | None = None,
    store: TenantStore | None = None,
) -> Collected:
    cfg = cfg or get_discovery_cfg()
    store = store or open_store(tenant_id)
    planner.check_licence(cfg, tenant_id, inp.sources)

    prior = store.get_job(inp.idempotency_key)
    if prior and prior["status"] in ("completed", "partial") and prior["output_json"]:
        stored = DiscoveryOutput.model_validate_json(prior["output_json"])
        replay = stored.model_copy(update={
            "replayed": True,
            "stats": stored.stats.model_copy(update={
                "written": 0, "merged_into_existing": 0, "sent_to_review": 0,
            }),
        })
        return Collected(tenant_id, inp, stored.job_id, stored.plan, replay=replay)

    plan_ = planner.plan(cfg, tenant_id, inp.criteria.countries, inp.sources)
    job_id = str(uuid.uuid4())
    store.start_job(inp.idempotency_key, job_id, inp.model_dump_json())
    out = Collected(tenant_id, inp, job_id, plan_)

    for code in planner.sources_in(plan_):
        tool = cfg.sources[code].tool
        countries = [c for c, codes in plan_.items() if code in codes]
        call = call_tool(
            tool, criteria=inp.criteria.model_dump(), countries=countries, limit=inp.max_results
        )
        if not call.ok:
            out.errors_by_source[code] = str(call.error or "unknown error")[:300]
            continue
        try:
            for item in (call.result or {}).get("records", []):
                record = RawRecord.model_validate(item)
                if record.source_code != code:  # a connector cannot speak for another
                    raise ValueError(f"record claims source {record.source_code}")
                out.records.append(record)
        except (ValidationError, ValueError, AttributeError) as exc:
            out.errors_by_source[code] = f"malformed connector output: {exc}"[:300]
    return out


# --- stage 2: resolve ---------------------------------------------------------------
@dataclass
class _Existing:
    row: dict[str, Any]

    @property
    def key(self) -> str:
        return self.row["name_key"]

    @property
    def domain(self) -> str | None:
        return self.row["domain"]

    @property
    def country(self) -> str:
        return self.row["country"]


def matches_criteria(values: dict[str, Any], c: ICPCriteria) -> tuple[bool, str]:
    """Unknown values do not match a filter on that field: we never assume."""
    if values.get("country") not in c.countries:
        return False, "country"
    if c.states_or_cities:
        wanted = {s.lower() for s in c.states_or_cities}
        if str(values.get("city") or "").lower() not in wanted:
            return False, "city"
    if c.industries and values.get("industry_id") not in c.industries:
        return False, "industry"
    year = values.get("founded_year")
    if c.founded_after is not None and (year is None or year <= c.founded_after):
        return False, "founded_year"
    if c.founded_before is not None and (year is None or year >= c.founded_before):
        return False, "founded_year"
    if c.employee_bands and values.get("employee_band") not in c.employee_bands:
        return False, "employee_band"
    if c.revenue_bands and values.get("revenue_band") not in c.revenue_bands:
        return False, "revenue_band"
    if c.keywords:
        key = name_key(str(values.get("name", "")))
        if not any(name_key(k) in key for k in c.keywords):
            return False, "keywords"
    return True, ""


def _statements_from_rows(rows: list[dict[str, Any]]) -> dict[tuple[str, str], SourceValues]:
    return {
        (r["source_code"], r["source_ref"]): SourceValues(
            r["source_code"], r["source_ref"], float(r["confidence"]), json.loads(r["values_json"])
        )
        for r in rows
    }


def _status(confidence: float, threshold: float, current: str | None = None) -> str:
    if current == "verified":
        return "verified"
    return "active" if confidence >= threshold else "pending_verification"


def resolve(
    collected: Collected, cfg: DiscoveryCfg | None = None, store: TenantStore | None = None
) -> DiscoveryOutput:
    if collected.replay is not None:
        return collected.replay
    cfg = cfg or get_discovery_cfg()
    store = store or open_store(collected.tenant_id)
    inp, threshold = collected.inp, cfg.low_confidence_threshold
    stats = DiscoveryStats(found=len(collected.records), errors_by_source=collected.errors_by_source)

    # 1. normalise
    norm: list[NormRecord] = []
    for raw in collected.records:
        record = normalise(raw, cfg.sources[raw.source_code])
        if record:
            norm.append(record)

    # 2. dedupe within the batch
    clusters, review_pairs = cluster(norm, cfg.dedupe.merge_at, cfg.dedupe.review_from)
    review: list[ReviewItem] = [
        ReviewItem(left=str(norm[i].values["name"]), right=str(norm[j].values["name"]),
                   country=norm[i].country, similarity=round(sim, 3), reason=reason)
        for i, j, sim, reason in review_pairs
    ]

    # 3. match each cluster against companies already in the tenant's database
    existing = [_Existing(r) for r in store.candidates(
        {r.country for r in norm}, {r.domain for r in norm if r.domain}
    )]
    groups: dict[str, list[NormRecord]] = {}   # existing company id or "new:<n>" -> records
    for n, members in enumerate(clusters):
        records = [norm[i] for i in members]
        target = None
        for ex in existing:
            outcomes = [decide(r, ex, cfg.dedupe.merge_at, cfg.dedupe.review_from) for r in records]
            if any(o[0] == "merge" for o in outcomes) and not any(
                o[2] == "domains differ" for o in outcomes
            ):
                target = ex.row["id"]
                break
            for (decision, sim, reason), rec in zip(outcomes, records, strict=True):
                if decision == "review":
                    review.append(ReviewItem(left=str(rec.values["name"]), right=ex.row["name"],
                                             country=rec.country, similarity=round(sim, 3),
                                             reason=f"{reason} (existing company)"))
        groups.setdefault(target or f"new:{n}", []).extend(records)
    stats.deduplicated = len(norm) - sum(1 for k in groups if k.startswith("new:"))

    # 4. merge + confidence, then 5. filter by the ICP
    existing_by_id = {ex.row["id"]: ex.row for ex in existing}
    candidates: list[dict[str, Any]] = []
    for gid, records in groups.items():
        statements = {}
        row = existing_by_id.get(gid)
        if row:
            statements = _statements_from_rows(store.sources_for(gid))
        for r in records:
            statements[(r.source_code, r.source_ref)] = SourceValues(
                r.source_code, r.source_ref, r.reliability, r.values
            )
        merged = merge(list(statements.values()))
        values, confidence = merged.values, merged.confidence
        if row and row["status"] == "verified":
            # Never overwrite verified data with lower-confidence data (§3.1).
            values = {k: row[k] for k in values if row.get(k) is not None} | {
                k: v for k, v in values.items() if row.get(k) is None
            }
            confidence = max(float(row["confidence"]), confidence)
        ok, _ = matches_criteria(values, inp.criteria)
        if not ok:
            stats.excluded_by_criteria += 1
            continue
        candidates.append({
            "id": gid if row else str(uuid.uuid4()),
            "existing": row,
            "values": values,
            "confidence": confidence,
            "status": _status(confidence, threshold, row["status"] if row else None),
            "records": records,
        })
    candidates.sort(key=lambda c: (-c["confidence"], str(c["values"].get("name"))))
    candidates = candidates[: inp.max_results]

    # 6. write: company + provenance + events in ONE transaction
    with store.transaction():
        for cand in candidates:
            v = cand["values"]
            row_values = {
                "id": cand["id"], "name": v["name"], "name_key": name_key(str(v["name"])),
                **{k: v.get(k) for k in ("domain", "country", "city", "industry_id", "founded_year",
                                         "employee_band", "revenue_band", "website", "registry_id")},
                "confidence": cand["confidence"], "status": cand["status"],
            }
            if cand["existing"]:
                store.update_company(cand["id"], row_values)
                stats.merged_into_existing += 1
            else:
                store.insert_company(row_values)
                stats.written += 1
                store.emit("CompanyDiscovered", cand["id"], {
                    "company_id": cand["id"], "job_id": collected.job_id,
                    "confidence": cand["confidence"], "status": cand["status"],
                })
            for r in cand["records"]:
                store.upsert_source({
                    "company_id": cand["id"], "source_code": r.source_code,
                    "source_type": r.source_type, "source_ref": r.source_ref,
                    "source_url": r.source_url, "collected_at": r.collected_at.isoformat(),
                    "confidence": r.reliability,
                    "verification_status": "registry_confirmed" if r.source_type == "registry" else "unverified",
                    "fields": sorted(r.values), "values": r.values, "synthetic": r.synthetic,
                })
            if cand["status"] == "pending_verification":
                stats.flagged_low_confidence += 1
                store.emit("CompanyFlaggedForVerification", cand["id"], {
                    "company_id": cand["id"], "confidence": cand["confidence"],
                })
        for item in review:
            store.add_review(item.left, item.right, item.country, item.similarity, item.reason)
        stats.sent_to_review = len(review)

        companies = [
            Company(
                id=c["id"], confidence=c["confidence"], status=c["status"],
                **{k: c["values"].get(k) for k in Company.model_fields
                   if k not in ("id", "confidence", "status")},
            )
            for c in candidates
        ]
        sources = [
            CompanySource(
                company_id=row["company_id"], source_code=row["source_code"],
                source_type=row["source_type"], source_ref=row["source_ref"],
                source_url=row["source_url"], collected_at=row["collected_at"],
                confidence=row["confidence"], verification_status=row["verification_status"],
                fields=json.loads(row["fields_json"]), synthetic=bool(row["synthetic"]),
            )
            for c in candidates for row in store.sources_for(c["id"])
        ]
        if collected.errors_by_source and not collected.records:
            status = "failed"
        elif collected.errors_by_source:
            status = "partial"
        else:
            status = "completed"
        output = DiscoveryOutput(
            job_id=collected.job_id, idempotency_key=inp.idempotency_key, status=status,
            plan=collected.plan, companies=companies, sources=sources, review_queue=review,
            stats=stats,
        )
        store.finish_job(inp.idempotency_key, status, output.model_dump_json())
    return output


def run_discovery(
    inp: DiscoveryInput, tenant_id: str, call_tool: ToolCaller,
    cfg: DiscoveryCfg | None = None, store: TenantStore | None = None,
) -> DiscoveryOutput:
    """Both stages in one call (tests, scripts, the future orchestrator)."""
    collected = collect(inp, tenant_id, call_tool, cfg, store)
    return resolve(collected, cfg, store)
