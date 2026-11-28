# Claims and their checks

Every claim the README and the MCP tool description make, with the check that backs it. "Live" means a run against the real engines with the released code; "test" names a case in `tests/test_search.py`, which runs offline against recorded replies. A claim without a row here does not belong in the README.

Last checked against version 0.1.0.

| # | Claim | Where | Check | Result |
|---|---|---|---|---|
| 1 | Asks SearXNG, Exa and Parallel at once | README, tool | Live `omnipoll 'reciprocal rank fusion' -n 3`: three engines report their own latency in one run; backends run on a thread pool (`core.search`) | Holds |
| 2 | Runs with no API keys and no account | README, tool | Live run with `EXA_API_KEY` and `PARALLEL_API_KEY` unset in the shell and in the server's environment: Exa and Parallel `ok` | Holds |
| 3 | `search_coverage` is `full`, `degraded` or `failed`, with which engines failed and why | README, tool | Live: `--backends exa,parallel` gave `full`; the default run gave `degraded` naming SearXNG and its engines; `--private` with SearXNG's engines refusing gave `failed`. Tests: degraded and failed verdicts | Holds |
| 4 | `failed` exits with status 1 | README | Live `--private` run with every SearXNG engine refusing: exit 1. Test: CLI failure exit | Holds |
| 5 | Results merge by URL (tracking parameters stripped, duplicates joined, broken URLs dropped) | README, tool | Tests: canonicalisation, tracking parameters, reddit mirrors, broken URLs counted in `dropped_invalid_urls` | Holds |
| 6 | Reciprocal rank fusion; a page two engines found outranks one an engine put first; each result says who found it | README, tool | Live: the Pinecone page found by Exa and Parallel scores 0.032002 against 0.016393 for single-engine pages, with `found_by` and `agreement`. Test: fusion order | Holds |
| 7 | An `ok` engine with `result_count: 0` found nothing; a `failed` one found nothing reliable | README, tool | Tests: empty `ok` reply, failed backends with HTTP, timeout and format errors | Holds |
| 8 | `engines_unresponsive` lists SearXNG engines that hit a CAPTCHA or timed out | README, tool | Live JSON: `duckduckgo (CAPTCHA)` and `google cse (Suspended: too many requests)` listed on the failed SearXNG entry, through the CLI and through the MCP server. Test: every engine refusing | Holds |
| 9 | A sub-engine failing alone does not downgrade the verdict; SearXNG fails only when all its engines failed | README | Tests: CAPTCHA'd engine with other results stays `full`; every engine refusing is a failed backend | Holds |
| 10 | `--private` sends the query to SearXNG only; combining it with Exa or Parallel is an error | README, tool | Live: `--private` requests only `searxng`; `--private --backends exa` exits 1 with an error. Live through MCP: `private=true` gives `backends_requested: ["searxng"]`. Test: a network guard sees no request to Exa or Parallel | Holds |
| 11 | What each engine receives (table), and the `omnipoll/<version>` User-Agent | README | Code: `searxng_backend`, `exa_backend`, `parallel_backend` request bodies; test: User-Agent header | Holds |
| 12 | Keys are sent as headers and never printed, logged or returned | README | Test: keys reach the headers and appear in no output | Holds |
| 13 | Key headers are untested against paid accounts | README | No keyed account is used in testing | Holds (stated as a limit) |
| 14 | `uvx omnipoll`, `pip install omnipoll`, `uvx omnipoll mcp` | README | The same commands from the built wheel in an isolated environment: `uvx --isolated --from <wheel> omnipoll --version` prints 0.1.0; `uvx --isolated --from <wheel> omnipoll mcp` lists `web_search` over stdio. The PyPI name resolves after the first release | Holds for the wheel; PyPI pending |
| 15 | HTTP mode listens on loopback only and rejects a foreign `Host` or `Origin` | README | Live against `omnipoll mcp --http --port 8778`: foreign Host 421, foreign Origin 403; `--host 0.0.0.0` is refused | Holds |
| 16 | Without OmniRead, each requested read says `read_unavailable` and the search still runs | README, tool | Test: read-top without OmniRead | Holds |
| 17 | With OmniRead, `--read-top K` attaches OmniRead's verdict or `read_failed` with a reason | README, tool | Live `--read-top 2`: one page `incomplete` with OmniRead's pagination evidence, one PDF `read_failed` with the extraction error | Holds |
| 18 | Parallel returns about ten results regardless of `-n` | README | Live: 10 results from Parallel with `-n 2` and `-n 3` | Holds |
| 19 | Without a SearXNG instance, normal searches run on Exa and Parallel and private searches fail | README | Tests: unreachable SearXNG is a failed backend; private with SearXNG failed is `failed` | Holds |
| 20 | One tool, `web_search`, over stdio; `omnipoll mcp --http` for loopback HTTP | README, tool | Live: `mcporter list` shows one tool on the HTTP server and on the stdio server. Test: one tool whose description states the contract | Holds |
| 21 | The settings in `docs/searxng.md` give a working local SearXNG | README (links it) | Live: the same engine block on a local instance loads Startpage and Mojeek (`/config` lists them enabled) and `omnipoll --private` returns `full` with 19 results while DuckDuckGo and Google CSE refuse | Holds |
