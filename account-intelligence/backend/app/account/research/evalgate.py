"""The automatic evaluation gate (§4.2, §4.7). A report is saved ONLY if it passes.

  citation coverage   cited factual sentences / factual sentences  (>= min, target 0.9)
                      "Inferred: ..." sentences are opinions, not facts, and are exempt
  hallucination       each cited sentence must be supported by the text it cites:
                      offline - lexical judge: share of content words found in the cited
                                chunks >= support_threshold, and EVERY number must appear there
                      live    - the same, plus an LLM judge on the cited text
                      a citation to an id that does not exist is a hallucination too
  PII                 no email address or phone number anywhere in the report
  evidence            every cite_required section (1-5) must have supported content
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..crawl import split_sentences
from ..redaction import EMAIL_RE, PHONE_RE
from ..schemas import EvalResult, HallucinationFlag, ReportSection
from .index import terms

CITE = re.compile(r"\[c:([\w.]+)\]")
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


@dataclass
class SentenceCheck:
    section: str
    sentence: str
    inferred: bool
    cited: bool
    support: float
    flag: str | None


def strip_cites(sentence: str) -> str:
    return " ".join(CITE.sub("", sentence).split()).replace(" .", ".")


def check_sentence(section: str, sentence: str, evidence: dict[str, str],
                   threshold: float) -> SentenceCheck:
    inferred = sentence.startswith("Inferred:")
    ids = CITE.findall(sentence)
    if inferred:
        return SentenceCheck(section, sentence, True, bool(ids), 1.0, None)
    if not ids:
        return SentenceCheck(section, sentence, False, False, 0.0, "uncited factual sentence")
    unknown = [i for i in ids if i not in evidence]
    if unknown:
        return SentenceCheck(section, sentence, False, True, 0.0, f"cites unknown source {unknown[0]}")
    text = strip_cites(sentence)
    cited = " ".join(evidence[i] for i in ids)
    words = set(terms(text))
    have = set(terms(cited))
    support = (len(words & have) / len(words)) if words else 1.0
    nums = {n.replace(",", "") for n in NUMBER.findall(text)}
    cited_nums = {n.replace(",", "") for n in NUMBER.findall(cited)}
    missing = sorted(nums - cited_nums)
    if missing:
        return SentenceCheck(section, sentence, False, True, 0.0,
                             f"number {missing[0]} not in the cited source")
    if support < threshold:
        return SentenceCheck(section, sentence, False, True, round(support, 2),
                             f"only {support:.0%} of the sentence is supported by its citation")
    return SentenceCheck(section, sentence, False, True, round(support, 2), None)


def evaluate(sections: list[ReportSection], evidence: dict[str, str], required: list[str],
             min_coverage: float, max_halluc: float, threshold: float,
             attempts: int = 1) -> tuple[EvalResult, list[SentenceCheck]]:
    checks: list[SentenceCheck] = []
    pii: list[str] = []
    for sec in sections:
        for sentence in split_sentences(sec.text):
            checks.append(check_sentence(sec.key, sentence, evidence, threshold))
        if EMAIL_RE.search(sec.text) or PHONE_RE.search(sec.text):
            pii.append(sec.key)
    factual = [c for c in checks if not c.inferred]
    cited = [c for c in factual if c.cited]
    halluc = [c for c in cited if c.flag]
    coverage = (len(cited) / len(factual)) if factual else 0.0
    rate = (len(halluc) / len(cited)) if cited else 0.0
    reasons = []
    if coverage < min_coverage:
        reasons.append(f"citation coverage {coverage:.2f} is below {min_coverage:.2f}")
    if rate > max_halluc:
        reasons.append(f"hallucination rate {rate:.2f} is above {max_halluc:.2f}")
    if pii:
        reasons.append("contact details found in sections: " + ", ".join(pii))
    by_key = {s.key: s for s in sections}
    empty = [k for k in required if not any(
        c.section == k and not c.inferred and not c.flag for c in checks)]
    if empty:
        reasons.append("no supported evidence for: " + ", ".join(
            by_key[k].title if k in by_key else k for k in empty))
    result = EvalResult(
        citation_coverage=round(coverage, 3), factual_sentences=len(factual),
        cited_sentences=len(cited),
        hallucination_flags=[HallucinationFlag(section=c.section, sentence=strip_cites(c.sentence),
                                               reason=c.flag or "") for c in checks if c.flag],
        hallucination_rate=round(rate, 3), pii_found=pii, passed=not reasons,
        attempts=attempts, reasons=reasons,
    )
    return result, checks


def repair(sections: list[ReportSection], checks: list[SentenceCheck]) -> list[ReportSection]:
    """Deterministic regeneration step: drop every flagged sentence (uncited or unsupported)."""
    bad = {(c.section, c.sentence) for c in checks if c.flag}
    out = []
    for sec in sections:
        kept = [s for s in split_sentences(sec.text) if (sec.key, s) not in bad]
        out.append(sec.model_copy(update={
            "text": " ".join(kept),
            "citations": sorted({i for s in kept for i in CITE.findall(s)}),
        }))
    return out
