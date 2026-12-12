# Adding a connector (aim: a fourth source in a day)

Every source is one small class with the same four methods (§3.7):

```python
class MySourceConnector(Connector):
    code = "my_source"                      # key under discovery.sources in agent.yaml

    def authenticate(self) -> None: ...     # raise if credentials are missing or rejected
    def capabilities(self) -> dict: ...     # countries, server-side filters, fields returned
    def search(self, criteria, countries, limit) -> Iterator[RawRecord]: ...
    def fetch_detail(self, source_ref) -> RawRecord | None: ...   # optional
```

`as_tool()` on the base class turns it into a ToolRegistry entry, so it needs no glue code.

## Steps

1. **Map, don't clean.** `search()` yields `RawRecord`s holding the values *as
   the source states them*: `name`, `country`, `domain`/`website`, `city`,
   `industry` or `sic_codes`, `founded_year`/`date_of_creation`,
   `employees`/`employee_band`, `revenue_band`, `registry_id`. Leave out
   anything the source does not say. The normaliser does all the cleaning.
2. **Every record needs a `source_url`** that a person can open, and the host must be
   on `discovery.fetch_allowlist`. Call `allowlist.check(url, …)` before any fetch.
3. **Register it in `agent.yaml`:**
   - `discovery.sources.<code>`: label, tool name, `source_type`, and `reliability`
     per §3.7 (registry 0.95, licensed 0.9, annual report 0.85, website 0.7,
     directory 0.6). The mentor approves the reliability value.
   - Add it to the `licences` of the tenants allowed to use it.
   - Add it to `country_strategy` for the countries it covers.
   - `tools.mocked` (fixture) or `tools.real`. Only ONE real integration is allowed per agent.
4. **Wire the tool:** add `"<tool-name>": MyConnector().as_tool` to
   `app/tools/mocks.py`. A real one gets an MCP server like
   `mcp_servers/companies_house_read.py` instead.
5. **Rate limits and retries:** reuse `RateLimiter` and the retry loop in
   `companies_house.py`. Honour `Retry-After`.
6. **Tests:** test the mapping (native item → RawRecord), the retry path with
   `httpx.MockTransport`, the licence guard, and one eval case that cites the new
   `doc_id`.

## Gotchas

- A connector may only emit records with its own `source_code`. The runner rejects
  anything else.
- Over-returning is safe, because the agent re-filters after merging. Inventing values is not.
- Never collect from platforms whose terms forbid it. Add them to
  `forbidden_sources` instead.
