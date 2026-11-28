# The search contract

`omnipoll` (CLI) and the MCP tool `web_search` find URLs; [OmniRead](https://github.com/ABCastor/omniread) reads them. A search response always says which backends answered, because a search where one of three engines silently timed out looks exactly like a complete one.

```
omnipoll "<query>" [--objective ..] [-n 10] [--backends searxng,exa,parallel]
           [--private] [--read-top K] [--timeout S] [--json]
web_search(query, objective?, num_results=10, backends?, private=false, read_top=0)
```

## `search_coverage` (read this first)

| value | meaning |
|---|---|
| `full` | every requested backend answered |
| `degraded` | some failed; `coverage_reason` and `backends[]` name them and give the reason |
| `failed` | none answered. The CLI exits 1. There are no results, which is not "no matches" |

Per backend: `status` (`ok`/`failed`), `reason` when failed (`HTTP 403`, `timeout after 20s`, `unreachable ...`, `format changed?`), `latency_ms`, `result_count`, `dropped_invalid_urls`, and for SearXNG `engines_unresponsive` (for example DuckDuckGo behind a CAPTCHA). An `ok` backend with `result_count: 0` found nothing; a `failed` one found nothing you can rely on. A SearXNG instance whose every engine failed counts as a failed backend, not an empty success.

Sub-engines failing inside SearXNG do not downgrade `search_coverage`: DuckDuckGo is often behind a CAPTCHA, and a verdict that is nearly always `degraded` carries no signal. They are always listed.

Per result: `url` (canonical), `title`, `snippet`, `published`, `found_by` (backends that returned it), `agreement` (how many), `ranks` (rank per backend), `score` (fusion), `engines` (SearXNG sub-engines), and `read` when `--read-top` is used.

## Reading results

`--read-top K` reads the top K results through OmniRead and attaches each page's completeness verdict, coverage, tier and bounded content under `results[].read`. A page that cannot be read is `read_failed` with its reason, never dropped. OmniRead is optional and installed next to omnipoll (`pip install 'omniread @ git+https://github.com/ABCastor/omniread.git'`); without it every requested read is `read_unavailable`, the top-level `reader` field says why, and the CLI also says so on stderr. The search itself still runs.

## Fusion

URLs are canonicalised first: `http` becomes `https`, the host is lower-cased, the fragment, trailing slash and default port are removed, tracking parameters are stripped (`utm_*`, `srsltid`, `fbclid`, `gclid`, ...; reddit `?tl=xx`; YouTube `vl`/`si`/`feature`), and reddit mirror hosts map to `www.reddit.com`. The dedupe key also ignores `www.` and parameter order. Broken URLs (`http:///x`, `javascript:`, no dot in the host) are dropped and counted per backend.

Ranking is reciprocal rank fusion, `score = Σ 1/(60 + rank)` over backends, each judged on its own top `-n`. A URL several backends return therefore outranks one that a single backend ranks first, and `agreement` shows why. The backends are complementary: SearXNG tends to do best on local news, Exa and Parallel on conceptual and documentation queries, hence all three by default.

## Backends and privacy

| backend | endpoint | notes |
|---|---|---|
| `searxng` | `OMNIPOLL_SEARXNG_URL` (default `http://127.0.0.1:8888`) | local; the only one `--private` uses; setup in [searxng.md](searxng.md) |
| `exa` | `https://mcp.exa.ai/mcp`, tool `web_search_exa` | keyless; requires a User-Agent header; the reply may be SSE |
| `parallel` | `https://search.parallel.ai/mcp`, tool `web_search` | keyless; plain JSON reply carrying a JSON document |

`--private` sends the query to SearXNG only. Combining it with `exa` or `parallel` is an error, never a silent downgrade. Without `--private` the query text and objective go to Exa and Parallel. Optional keys, read from the environment, are sent and never printed, logged or returned: `EXA_API_KEY` (as `x-api-key`) and `PARALLEL_API_KEY` (as a Bearer token). That header wiring follows the vendors' documented conventions and is not tested against a keyed account.

A new backend is one function `(Query, Http) -> BackendOutcome` added to `BACKENDS` in `src/omnipoll/core.py`.

## MCP server

`omnipoll mcp` (also installed as `omnipoll-mcp`) serves the one tool over stdio. `omnipoll mcp --http --port 8778` serves streamable HTTP on `127.0.0.1` instead, with DNS-rebinding protection; it has no authentication, so it refuses non-loopback hosts.

## Tests

`tests/test_search.py` runs offline against recorded replies in `tests/fixtures/` (a SearXNG reply with a CAPTCHA'd engine, a broken URL and tracking parameters; an SSE-framed Exa reply; a Parallel reply) behind an autouse guard that fails any test touching the network. It covers fusion, degraded and failed verdicts, timeouts, `--private` making no request to Exa or Parallel, key handling, `--read-top` with and without OmniRead, the CLI and the MCP tool.
