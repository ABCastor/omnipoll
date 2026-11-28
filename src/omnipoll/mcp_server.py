"""MCP server exposing one tool, ``web_search``, over stdio or loopback HTTP."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from . import PACKAGE, core

TOOL_DESCRIPTION = """Search the web with several engines at once and get told which of them answered.

Runs the query on a SearXNG instance, Exa and Parallel in parallel (no API keys needed),
merges the URLs (tracking parameters stripped, duplicates joined, broken URLs dropped)
and ranks them by reciprocal rank fusion. A URL several backends return ranks higher;
`found_by` and `agreement` show which backends returned it.

Check `search_coverage` before relying on the results:

- `full`: every requested backend answered.
- `degraded`: some backends failed; `coverage_reason` and `backends[]` name them and say
  why. The results are real but come from fewer sources than asked for.
- `failed`: no backend answered. There are no results, which is not the same as "no matches".

An `ok` backend with `result_count: 0` truly found nothing; a `failed` one found nothing
you can rely on. `backends[].engines_unresponsive` lists SearXNG sub-engines that hit a
CAPTCHA or timed out.

This tool finds pages; it does not read them. Snippets are fragments, not content. To use
what a page says, read it with OmniRead (its `read_url` tool), which returns the full page
with a completeness verdict. `read_top=K` reads the top K results through OmniRead in this
call when OmniRead is installed next to this server (`results[].read`; otherwise each says
`read_unavailable`); it is slower, so use it only when you need the content now.

`objective` is one sentence on what you are looking for (Exa and Parallel use it).
`private=true` queries only SearXNG, so nothing about the query reaches Exa or Parallel;
use it for anything personal. Combining it with other backends is an error.
"""


def create_server():
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise SystemExit(f"the MCP server needs the MCP SDK (pip install 'mcp>=1,<2'): {exc}") from exc

    server = FastMCP(PACKAGE)

    @server.tool(description=TOOL_DESCRIPTION)
    async def web_search(
        query: str,
        objective: str | None = None,
        num_results: int = 10,
        backends: list[str] | None = None,
        private: bool = False,
        read_top: int = 0,
    ) -> dict:
        # Backends block on the network: run on a worker thread so the loop keeps answering.
        response = await asyncio.to_thread(
            core.search,
            query,
            objective=objective,
            limit=num_results,
            backends=backends,
            private=private,
            read_top=read_top,
        )
        return core.to_dict(response)

    return server


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog=f"{PACKAGE} mcp", description="Run the MCP server (stdio by default).")
    parser.add_argument(
        "--http", action="store_true", help="Serve streamable HTTP on a loopback address instead of stdio"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8778)
    args = parser.parse_args(argv)
    server = create_server()
    if not args.http:
        server.run(transport="stdio")
        return
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("--host must be a loopback address; the server has no authentication")
    from mcp.server.transport_security import TransportSecuritySettings

    server.settings.host = args.host
    server.settings.port = args.port
    hosts = [f"{args.host}:{args.port}", f"localhost:{args.port}"]
    server.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=[f"http://{h}" for h in hosts],
    )
    server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
