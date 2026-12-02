<h1><img src="https://raw.githubusercontent.com/ABCastor/omnipoll/main/docs/assets/omnipoll-header.svg" width="91" height="72" align="absmiddle" alt=""> <img src="https://raw.githubusercontent.com/ABCastor/omnipoll/main/docs/assets/omnipoll-title.svg" width="161" align="absmiddle" alt="OmniPoll"></h1>

<!-- TODO(film): the launch film goes here as docs/assets/omnipoll-film.mp4 with its poster, once it is delivered. -->

OmniPoll is a web search tool for AI agents, a command line and an [MCP](https://modelcontextprotocol.io/) server, that asks [SearXNG](https://docs.searxng.org/), [Exa](https://exa.ai/) and [Parallel](https://parallel.ai/) the same question at once and reports which of them answered.

[![Checks](https://github.com/ABCastor/omnipoll/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/ABCastor/omnipoll/actions/workflows/checks.yml)

<!-- mcp-name: io.github.ABCastor/omnipoll -->

A search where one of three engines silently timed out looks exactly like a complete one. So every OmniPoll response opens with a verdict, `search_coverage`: `full` when every engine answered, `degraded` when some failed (and which, and why), `failed` when none did. Results are merged by URL and ranked by [reciprocal rank fusion](https://cormack.uwaterloo.ca/cormacksigir09-rrf.pdf), so a page that two engines found outranks a page that one engine put first, and each result says who found it.

Exa and Parallel are used through their keyless endpoints, so it runs with no API keys and no account.

## Install

Requires Python 3.13 or later. With [uv](https://docs.astral.sh/uv/):

```sh
uvx omnipoll 'reciprocal rank fusion'
```

or with pip:

```sh
pip install omnipoll
omnipoll 'reciprocal rank fusion' --json
```

**Status:** version 0.1.0; the first PyPI release is being prepared. Until it is out, install from GitHub: `uvx --from git+https://github.com/ABCastor/omnipoll omnipoll '<query>'`.

### As an MCP server

`omnipoll mcp` serves one tool, `web_search`, over stdio.

```sh
claude mcp add omnipoll -- uvx omnipoll mcp      # Claude Code
codex mcp add omnipoll -- uvx omnipoll mcp       # Codex
```

Any other client that takes a JSON server list:

```json
{
  "mcpServers": {
    "omnipoll": { "command": "uvx", "args": ["omnipoll", "mcp"] }
  }
}
```

To share one server between several agents, run `omnipoll mcp --http --port 8778` and point each client at `http://127.0.0.1:8778/mcp`. HTTP mode has no authentication, so it listens on loopback only and rejects requests whose `Host` or `Origin` is not that address.

## What a search looks like

This is a real run, with the local SearXNG instance's two engines both refusing:

```text
$ omnipoll 'reciprocal rank fusion' -n 3
Search: 'reciprocal rank fusion'
Search coverage: degraded - answered without: searxng (no results and every engine failed: duckduckgo (CAPTCHA), google cse (Suspended: too many requests))
  searxng: failed, 702 ms, FAILED: no results and every engine failed: duckduckgo (CAPTCHA), google cse (Suspended: too many requests)
  exa: ok, 692 ms, 3 results
  parallel: ok, 867 ms, 10 results

1. Reciprocal rank fusion
   https://docs.pinecone.io/guides/search/reciprocal-rank-fusion
   found by 2: exa, parallel (score 0.032002)
   When you rank the same set of documents two different ways, for example, a full-text (BM25) search and a semantic (dense-vector) search, the scores live on different, incomparable scales. Adding or av

2. Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods
   https://cormack.uwaterloo.ca/cormacksigir09-rrf.pdf
   found by 1: exa (score 0.016393)
   In the search for such a method we came up with Reciprocal Rank Fu sion (RRF) to serve as a baseline. We found that RRF, when used to combine the results of IR methods (including learning to rank), al

3. Hybrid Search Scoring (RRF) - Foundry IQ (Azure AI Search) | Microsoft Learn
   https://learn.microsoft.com/en-us/azure/search/hybrid-search-ranking
   found by 1: parallel (score 0.016393)
   Reciprocal Rank Fusion (RRF) is an algorithm that evaluates search scores from multiple previously ranked results to produce a single, unified result set. In Foundry IQ (Azure AI Search), RRF is used
```

The results are real, but they come from two engines instead of three, and the agent is told so before it reads them. With `--json` (and from the MCP tool) the same verdict arrives as data, one entry per engine:

```json
{
  "backend": "searxng",
  "status": "failed",
  "latency_ms": 174,
  "result_count": 0,
  "reason": "no results and every engine failed: duckduckgo (CAPTCHA), google cse (Suspended: too many requests)",
  "dropped_invalid_urls": 0,
  "engines_unresponsive": [
    { "engine": "duckduckgo", "reason": "CAPTCHA" },
    { "engine": "google cse", "reason": "Suspended: too many requests" }
  ]
}
```

An engine that answered with nothing is `ok` with `result_count: 0`, which means nothing was found. A `failed` engine found nothing you can rely on. When no engine answers, `search_coverage` is `failed` and the command exits with status 1, so a script cannot mistake an outage for an empty result. Every field is described in [docs/contract.md](https://github.com/ABCastor/omnipoll/blob/main/docs/contract.md).

## Private searches

```sh
omnipoll 'a question about my own health' --private
```

`--private` (or `private=true` in the MCP tool) sends the query to your SearXNG instance only. Asking for `--private` together with Exa or Parallel is an error, never a quiet downgrade. Where each part of a request goes:

| Engine | Receives | Runs |
|---|---|---|
| SearXNG | the query | on your machine; the engines it forwards to see the query and your IP address, but no cookies or account |
| Exa | the query, the objective and the result count | Exa's servers, keyless unless `EXA_API_KEY` is set |
| Parallel | the query and the objective | Parallel's servers, keyless unless `PARALLEL_API_KEY` is set |

Every request carries an `omnipoll/<version>` User-Agent. Without `--private`, the query goes to all three. Keys, when set, are sent as headers and never printed, logged or returned.

OmniPoll needs a SearXNG instance with its JSON format enabled, at `http://127.0.0.1:8888` unless `OMNIPOLL_SEARXNG_URL` says otherwise. [docs/searxng.md](https://github.com/ABCastor/omnipoll/blob/main/docs/searxng.md) sets one up with Docker or from source in a few minutes. Without one, normal searches still run on Exa and Parallel and report SearXNG as failed; private searches fail.

## Reading the results with OmniRead

OmniPoll finds pages and returns snippets, which are fragments. Its sibling [OmniRead](https://github.com/ABCastor/omniread) reads a page and says whether the read was complete. Install both in the same environment and `--read-top K` (or `read_top=K` in the MCP tool) reads the top K results in the same call:

```sh
pip install omnipoll 'omniread @ git+https://github.com/ABCastor/omniread.git'
omnipoll 'reciprocal rank fusion' --read-top 2 --json
```

Each read result carries OmniRead's verdict (`complete`, `incomplete`, `unknown`) or `read_failed` with the reason; a page is never dropped because it could not be read. Without OmniRead installed, each requested read says `read_unavailable` and the search itself still runs. For agents, the usual split is two tools: `web_search` from OmniPoll to find, `read_url` from OmniRead to read.

## Limits

- **SearXNG is only as good as the engines behind it.** DuckDuckGo often answers SearXNG with a CAPTCHA, and Google's programmable search engine stops answering after too many requests; the run above shows both. A sub-engine failing on its own is listed under `engines_unresponsive` without downgrading the verdict, because DuckDuckGo is refused so often that a verdict counting it would almost always read `degraded`. SearXNG as a whole counts as failed only when every one of its engines failed.
- **The keyless Exa and Parallel endpoints belong to those companies**, and they can rate-limit, change or close them. When one refuses or changes its reply format, its engine reports `failed` with the HTTP status or `format changed?`, and the search is `degraded`, not silently thinner.
- **The API key headers are not tested against paid accounts.** `EXA_API_KEY` goes out as `x-api-key` and `PARALLEL_API_KEY` as a Bearer token, following each vendor's documentation.
- **Each engine sets its own result count.** `-n` caps what OmniPoll returns and what it asks Exa for; Parallel returns about ten results per query regardless, and fusion ranks each engine on its own top `-n`.
- **The HTTP server has no authentication**, which is why it refuses to bind anything except a loopback address.

Every claim in this README and in the MCP tool's description is tied to a check in [docs/claims.md](https://github.com/ABCastor/omnipoll/blob/main/docs/claims.md).

## License

[Apache-2.0](LICENSE).

<p><a href="https://abcastor.com"><img src="https://raw.githubusercontent.com/ABCastor/omnipoll/main/docs/castor-footer.svg" width="350" alt="Chip, the Castor beaver, Castor, we give a dam"></a></p>

<p><a href="https://emanuelegrusso.com"><img src="https://raw.githubusercontent.com/ABCastor/omnipoll/main/docs/credit/by-ema.svg" alt="By Emanuele Russo"></a></p>
