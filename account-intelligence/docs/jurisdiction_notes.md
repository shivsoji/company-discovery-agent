# Jurisdiction rules: one page per country (DRAFT)

> **Not legal advice. Not yet reviewed by Legal.** This explains what
> `backend/config/jurisdiction_rules.yaml` encodes so Legal can review it quickly.
> The rules engine (`app/account/contacts/jurisdiction.py`) reads only the YAML,
> so a rule change never needs a code change.

**How it is applied.** The contact's jurisdiction is the country the person is
based in (from the source), falling back to the company's country. The engine
returns `allowed`, the `basis` it found (or `None`), and a reason. A contact is
contactable only when it has a verified business email, is not suppressed or opted
out, AND the jurisdiction yields a basis.

| Country | Regime | Email basis in sandbox | What has to be on file |
|---|---|---|---|
| GB | UK GDPR + PECR | legitimate interest | Tenant's LIA for GB; opt-out in every message |
| IE / FR / NL | EU GDPR + ePrivacy | legitimate interest | Tenant's LIA for that country |
| DE | GDPR + UWG §7 | consent | A "granted" consent record |
| IN | DPDP Act 2023 | consent | A "granted" consent record after notice |
| SG | PDPA (business contact info excluded) | business contact | Nothing extra; DNC check for phone |
| AE | PDPL | consent | A "granted" consent record |
| US | CAN-SPAM | opt-out model | Unsubscribe link and physical address in every message |
| CA | CASL | consent or conspicuous publication | Consent record, or the address published on the company website without a "no solicitation" statement |
| other | n/a | consent | Treated as most restrictive |

**Open questions for Legal**
1. Should IN B2B outreach rely on DPDP consent only, or is there a legitimate-use ground for it?
2. Is the CA "conspicuous publication" exception safe to rely on in this form?
3. How long should consent and LIA evidence be retained?
