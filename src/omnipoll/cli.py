"""Command line: ``omnipoll "<query>" [options]``, or ``omnipoll mcp`` to serve MCP."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from . import PACKAGE, __version__, core


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PACKAGE,
        description="Search the web with several engines at once and say which of them answered.",
        epilog=f"Run `{PACKAGE} mcp` for the MCP server (stdio; `{PACKAGE} mcp --http` for loopback HTTP).",
    )
    parser.add_argument("query")
    parser.add_argument("--objective", help="What you are looking for, in a sentence (default: the query)")
    parser.add_argument("-n", "--num-results", type=_positive_int, default=10, metavar="N")
    parser.add_argument(
        "--backends",
        metavar="LIST",
        help="Comma-separated backends (default: searxng,exa,parallel; with --private: searxng)",
    )
    parser.add_argument(
        "--private",
        action="store_true",
        help="Query only SearXNG; nothing is sent to Exa or Parallel",
    )
    parser.add_argument(
        "--read-top", type=_non_negative_int, default=0, metavar="K",
        help="Also read the top K results with OmniRead and attach each completeness verdict",
    )
    parser.add_argument("--timeout", type=float, default=core.DEFAULT_TIMEOUT_SECONDS, metavar="SECONDS")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--version", action="version", version=f"{PACKAGE} {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["mcp"]:  # `omnipoll -- mcp` searches for the word instead
        from . import mcp_server

        mcp_server.main(argv[1:])
        return 0
    args = _parser().parse_args(argv)
    try:
        response = core.search(
            args.query,
            objective=args.objective,
            limit=args.num_results,
            backends=[b.strip() for b in args.backends.split(",") if b.strip()] if args.backends else None,
            private=args.private,
            timeout=args.timeout,
            read_top=args.read_top,
        )
    except core.SearchError as exc:
        print(f"{PACKAGE}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    if args.as_json:
        print(json.dumps(core.to_dict(response), ensure_ascii=False, indent=2))
    else:
        print(core.render_text(response))
    if response.reader and response.reader.startswith("unavailable"):
        print(f"{PACKAGE}: results were not read: {response.reader.removeprefix('unavailable: ')}", file=sys.stderr)
    # Nothing answered is a failure; a degraded search still returns results and says so.
    return 1 if response.search_coverage == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
