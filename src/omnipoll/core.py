"""Fan a query out to several search backends and say which of them answered.

``search()`` queries each backend in parallel, canonicalises and fuses the URLs
(reciprocal rank fusion), and returns the hits together with a per-backend status and an
overall ``search_coverage`` verdict, so a caller always knows which sources answered and
which failed. See ``docs/contract.md``.

Backends (no API key required):

* ``searxng``  - a SearXNG instance (``OMNIPOLL_SEARXNG_URL``, default
  ``http://127.0.0.1:8888``). The only backend used by ``private=True``.
* ``exa``      - Exa's keyless MCP endpoint (needs a User-Agent header).
* ``parallel`` - Parallel's keyless MCP endpoint.

Adding a backend is one function ``(Query, Http) -> BackendOutcome`` registered in
``BACKENDS``. Network access goes through the injected ``Http`` callable, which is how
the test suite runs offline against recorded fixtures.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from . import PACKAGE, __version__

DEFAULT_SEARXNG_URL = "http://127.0.0.1:8888"
SEARXNG_URL_ENV = f"{PACKAGE.upper()}_SEARXNG_URL"
EXA_MCP_URL = "https://mcp.exa.ai/mcp"
PARALLEL_MCP_URL = "https://search.parallel.ai/mcp"
USER_AGENT = f"{PACKAGE}/{__version__}"
RRF_K = 60
DEFAULT_TIMEOUT_SECONDS = 20.0

Coverage = Literal["full", "degraded", "failed"]


class SearchError(ValueError):
    """The search request itself is invalid (not a backend failure)."""


# --- transport -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    text: str


type Http = Callable[[str, str, Mapping[str, str], bytes | None, float], HttpResponse]
"""Transport: ``http(method, url, headers, body, timeout) -> HttpResponse``."""


def urllib_http(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
) -> HttpResponse:
    """Default transport. Non-2xx statuses are returned, not raised."""

    request = Request(url, data=body, method=method, headers={"User-Agent": USER_AGENT, **headers})
    try:
        with urlopen(request, timeout=timeout) as response:
            return HttpResponse(response.status, response.read().decode("utf-8", "replace"))
    except HTTPError as exc:
        return HttpResponse(exc.code, exc.read().decode("utf-8", "replace"))


# --- data ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Query:
    text: str
    objective: str
    limit: int
    searxng_url: str
    env: Mapping[str, str]
    timeout: float


@dataclass(frozen=True, slots=True)
class RawHit:
    url: str
    title: str = ""
    snippet: str = ""
    published: str | None = None
    engines: tuple[str, ...] = ()


@dataclass(slots=True)
class BackendOutcome:
    """What one backend returned, before fusion."""

    hits: list[RawHit]
    # Sub-engines inside the backend that failed (SearXNG's ``unresponsive_engines``).
    engines_unresponsive: list[dict[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class BackendStatus:
    backend: str
    status: Literal["ok", "failed"]
    latency_ms: int
    result_count: int
    reason: str | None = None
    dropped_invalid_urls: int = 0
    engines_unresponsive: list[dict[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class SearchHit:
    url: str
    title: str
    snippet: str
    published: str | None
    found_by: list[str]
    agreement: int
    ranks: dict[str, int]
    score: float
    engines: list[str] = field(default_factory=list)
    read: dict | None = None


@dataclass(slots=True)
class SearchResponse:
    query: str
    objective: str
    private: bool
    search_coverage: Coverage
    coverage_reason: str
    backends_requested: list[str]
    backends: list[BackendStatus]
    results: list[SearchHit]
    fusion: str = f"reciprocal rank fusion, k={RRF_K}"
    # Which reader produced ``results[].read`` (``None`` when nothing was read).
    reader: str | None = None


class BackendFailure(Exception):
    """A backend could not answer; the message becomes the reported reason."""

    def __init__(self, reason: str, *, engines_unresponsive: list[dict[str, str]] | None = None) -> None:
        super().__init__(reason)
        self.engines_unresponsive = engines_unresponsive or []


# --- URL canonicalisation --------------------------------------------------------------

_TRACKING_PARAMS = frozenset(
    {"srsltid", "fbclid", "gclid", "gbraid", "wbraid", "msclkid", "yclid", "dclid", "igshid",
     "mc_cid", "mc_eid", "_ga", "_gl", "ref_src", "ref_url", "s_kwcid", "vero_id"}
)
_HOST_PARAMS = {  # params that are tracking/UI noise only on these registrable hosts
    "reddit.com": {"tl", "rdt", "share_id", "utm_name"},
    "youtube.com": {"vl", "feature", "si", "pp", "t_"},
    "youtu.be": {"si"},
}


def canonicalise_url(url: str) -> tuple[str, str] | None:
    """Return ``(display_url, dedupe_key)`` or ``None`` for a broken URL.

    Strips tracking parameters (``utm_*``, ``srsltid``, reddit ``?tl=xx`` ...), the
    fragment, a trailing slash and default ports, and upgrades http to https. The
    dedupe key additionally ignores a leading ``www.`` and query-parameter order.
    """

    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not host or "." not in host:
        return None
    if " " in host or host.startswith(".") or ".." in host:
        return None
    if host in {"old.reddit.com", "np.reddit.com", "new.reddit.com"}:
        host = "www.reddit.com"
    registrable = ".".join(host.split(".")[-2:])
    host_noise = _HOST_PARAMS.get(registrable, set())
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
        and key.lower() not in _TRACKING_PARAMS
        and key.lower() not in host_noise
    ]
    path = re.sub(r"/{2,}", "/", parts.path) or "/"
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    display = urlunsplit(("https", netloc, path, urlencode(query), ""))
    key_host = netloc.removeprefix("www.")
    key = urlunsplit(("https", key_host, path, urlencode(sorted(query)), ""))
    return display, key


# --- backends --------------------------------------------------------------------------


def _json_or_fail(response: HttpResponse, what: str) -> object:
    if response.status != 200:
        raise BackendFailure(f"HTTP {response.status} from {what}")
    try:
        return json.loads(response.text)
    except json.JSONDecodeError as exc:
        raise BackendFailure(f"{what} returned non-JSON ({exc.msg})") from None


def searxng_backend(query: Query, http: Http) -> BackendOutcome:
    """SearXNG JSON API. Reports engines that did not answer (CAPTCHA, timeout ...)."""

    base = query.searxng_url.rstrip("/")
    url = f"{base}/search?" + urlencode({"q": query.text, "format": "json"})
    try:
        data = _json_or_fail(http("GET", url, {"Accept": "application/json"}, None, query.timeout), "SearXNG")
    except (URLError, OSError) as exc:
        raise _network_failure(exc, f"SearXNG unreachable at {base}") from None
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise BackendFailure("SearXNG reply has no results list (is format=json enabled?)")
    unresponsive = [
        {"engine": str(item[0]), "reason": str(item[1])}
        for item in data.get("unresponsive_engines") or []
        if isinstance(item, (list, tuple)) and len(item) >= 2
    ]
    hits = [
        RawHit(
            url=str(item.get("url") or ""),
            title=str(item.get("title") or ""),
            snippet=str(item.get("content") or ""),
            published=item.get("publishedDate") or None,
            engines=tuple(str(e) for e in item.get("engines") or ()),
        )
        for item in data["results"]
        if isinstance(item, dict)
    ]
    if not hits and unresponsive:
        raise BackendFailure(
            "no results and every engine failed: "
            + ", ".join(f"{u['engine']} ({u['reason']})" for u in unresponsive),
            engines_unresponsive=unresponsive,
        )
    return BackendOutcome(hits=hits, engines_unresponsive=unresponsive)


def _mcp_call(url: str, tool: str, arguments: dict, query: Query, headers: Mapping[str, str], http: Http) -> str:
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    ).encode()
    request_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **headers,
    }
    try:
        response = http("POST", url, request_headers, body, query.timeout)
    except (URLError, OSError) as exc:
        raise _network_failure(exc, "unreachable") from None
    if response.status != 200:
        raise BackendFailure(f"HTTP {response.status}")
    raw = response.text.strip()
    if raw.startswith(("event:", "data:")) or "\ndata:" in raw:  # SSE framing
        raw = "\n".join(line[5:].strip() for line in raw.splitlines() if line.startswith("data:"))
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError:
        raise BackendFailure("reply is neither JSON nor SSE-wrapped JSON") from None
    if not isinstance(envelope, dict):
        raise BackendFailure("unexpected reply shape")
    if envelope.get("error"):
        message = envelope["error"].get("message") if isinstance(envelope["error"], dict) else envelope["error"]
        raise BackendFailure(f"MCP error: {str(message)[:200]}")
    result = envelope.get("result") or {}
    text = "\n".join(
        part.get("text", "") for part in result.get("content", []) if isinstance(part, dict)
    )
    if result.get("isError"):
        raise BackendFailure(f"tool error: {text[:200]}")
    return text


_EXA_BLOCK = re.compile(
    r"^Title: (?P<title>.*)\nURL: (?P<url>\S+)\n(?:Published: (?P<published>.*)\n)?", re.MULTILINE
)


def exa_backend(query: Query, http: Http) -> BackendOutcome:
    """Exa keyless MCP (``web_search_exa``); the reply may be SSE-framed text blocks."""

    headers = {}
    if key := query.env.get("EXA_API_KEY"):
        headers["x-api-key"] = key
    text = _mcp_call(
        EXA_MCP_URL,
        "web_search_exa",
        {"query": query.text, "objective": query.objective, "numResults": query.limit},
        query, headers, http,
    )
    matches = list(_EXA_BLOCK.finditer(text))
    hits = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end():end]
        body = re.sub(r"^(?:Author: .*\n)?Highlights:\n", "", body).strip()
        published = (match.group("published") or "").strip()
        hits.append(RawHit(
            url=match.group("url"),
            title=match.group("title").strip(),
            snippet=_squash(body)[:400],
            published=published if published and published.lower() != "null" else None,
        ))
    if not hits and text.strip():
        raise BackendFailure("Exa reply had text but no Title/URL blocks (format changed?)")
    return BackendOutcome(hits=hits)


def parallel_backend(query: Query, http: Http) -> BackendOutcome:
    """Parallel keyless MCP (``web_search``); the text payload is itself a JSON document."""

    headers = {}
    if key := query.env.get("PARALLEL_API_KEY"):
        headers["Authorization"] = f"Bearer {key}"
    text = _mcp_call(
        PARALLEL_MCP_URL,
        "web_search",
        {"objective": query.objective, "search_queries": [query.text]},
        query, headers, http,
    )
    try:
        payload = json.loads(text)
        items = payload["results"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise BackendFailure("Parallel reply has no results list (format changed?)") from None
    hits = [
        RawHit(
            url=str(item.get("url") or ""),
            title=str(item.get("title") or ""),
            snippet=_squash(_strip_markdown_links(" ".join(str(e) for e in item.get("excerpts") or ())))[:400],
            published=item.get("publish_date") or None,
        )
        for item in items
        if isinstance(item, dict)
    ]
    return BackendOutcome(hits=hits)


BACKENDS: dict[str, Callable[[Query, Http], BackendOutcome]] = {
    "searxng": searxng_backend,
    "exa": exa_backend,
    "parallel": parallel_backend,
}
DEFAULT_BACKENDS = ("searxng", "exa", "parallel")
PRIVATE_BACKENDS = ("searxng",)


def _strip_markdown_links(text: str) -> str:
    return re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _network_failure(exc: BaseException, prefix: str) -> Exception:
    """A timeout stays a timeout (named as one); anything else is an unreachable backend."""

    inner = getattr(exc, "reason", None) or exc
    if isinstance(inner, TimeoutError):
        return TimeoutError()
    return BackendFailure(f"{prefix}: {str(inner)[:160] or type(inner).__name__}")


# --- orchestration ---------------------------------------------------------------------


def resolve_backends(backends: list[str] | None, private: bool) -> list[str]:
    """Validate the requested backends. ``private`` allows only SearXNG, never silently."""

    requested = list(dict.fromkeys(backends)) if backends else list(PRIVATE_BACKENDS if private else DEFAULT_BACKENDS)
    unknown = [name for name in requested if name not in BACKENDS]
    if unknown:
        raise SearchError(f"Unknown backend(s) {unknown}; available: {sorted(BACKENDS)}")
    remote = [name for name in requested if name not in PRIVATE_BACKENDS]
    if private and remote:
        raise SearchError(f"private search sends no query to {remote}; use backends=searxng or drop private")
    return requested


def search(
    query: str,
    *,
    objective: str | None = None,
    limit: int = 10,
    backends: list[str] | None = None,
    private: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    http: Http | None = None,
    env: Mapping[str, str] | None = None,
    read_top: int = 0,
    reader: Callable[[str], dict] | None = None,
) -> SearchResponse:
    """Run the query on every requested backend in parallel and fuse the answers."""

    http = http or urllib_http  # resolved per call so tests and callers can swap the transport
    if not query or not query.strip():
        raise SearchError("query must not be empty")
    if limit < 1:
        raise SearchError("limit must be at least 1")
    if read_top < 0:
        raise SearchError("read_top must not be negative")
    env = os.environ if env is None else env
    requested = resolve_backends(backends, private)
    q = Query(
        text=query.strip(),
        objective=(objective or query).strip(),
        limit=limit,
        searxng_url=env.get(SEARXNG_URL_ENV) or DEFAULT_SEARXNG_URL,
        env=env,
        timeout=timeout,
    )

    started = time.monotonic()
    pool = ThreadPoolExecutor(max_workers=len(requested), thread_name_prefix=PACKAGE)
    futures = {name: pool.submit(_run_backend, name, q, http) for name in requested}
    wait(futures.values(), timeout=timeout + 1.0)
    pool.shutdown(wait=False, cancel_futures=True)

    statuses: list[BackendStatus] = []
    ranked: dict[str, list[RawHit]] = {}
    for name, future in futures.items():
        if future.done():
            status, hits = future.result()
        else:  # a hung connection: report it, never wait for it
            status = BackendStatus(name, "failed", int((time.monotonic() - started) * 1000), 0,
                                   reason=f"timeout after {timeout:g}s")
            hits = []
        statuses.append(status)
        ranked[name] = hits

    results = _fuse(ranked, statuses, limit)
    coverage, why = _verdict(statuses)
    response = SearchResponse(
        query=q.text,
        objective=q.objective,
        private=private,
        search_coverage=coverage,
        coverage_reason=why,
        backends_requested=requested,
        backends=statuses,
        results=results,
    )
    if read_top:
        _attach_reads(response, read_top, reader)
    return response


def _run_backend(name: str, query: Query, http: Http) -> tuple[BackendStatus, list[RawHit]]:
    began = time.monotonic()

    def elapsed() -> int:
        return int((time.monotonic() - began) * 1000)

    try:
        outcome = BACKENDS[name](query, http)
    except BackendFailure as exc:
        return BackendStatus(
            name, "failed", elapsed(), 0, reason=str(exc), engines_unresponsive=exc.engines_unresponsive
        ), []
    except TimeoutError:
        return BackendStatus(name, "failed", elapsed(), 0, reason=f"timeout after {query.timeout:g}s"), []
    except Exception as exc:  # a backend bug must show up as a failed backend, not crash the search
        return BackendStatus(name, "failed", elapsed(), 0,
                             reason=f"{type(exc).__name__}: {str(exc)[:160]}"), []
    return BackendStatus(
        name, "ok", elapsed(), len(outcome.hits), engines_unresponsive=outcome.engines_unresponsive
    ), outcome.hits


def _fuse(ranked: dict[str, list[RawHit]], statuses: list[BackendStatus], limit: int) -> list[SearchHit]:
    """Reciprocal rank fusion over canonical URLs. Agreement between backends adds score."""

    by_key: dict[str, SearchHit] = {}
    for status in statuses:
        seen_in_backend: set[str] = set()
        rank = 0
        for raw in ranked[status.backend]:
            canon = canonicalise_url(raw.url)
            if canon is None:
                status.dropped_invalid_urls += 1
                continue
            display, key = canon
            if key in seen_in_backend:
                continue
            seen_in_backend.add(key)
            rank += 1
            if rank > limit:  # every backend is judged on its own top ``limit``
                break
            hit = by_key.get(key)
            if hit is None:
                hit = by_key[key] = SearchHit(
                    url=display, title=raw.title, snippet=raw.snippet, published=raw.published,
                    found_by=[], agreement=0, ranks={}, score=0.0,
                )
            hit.found_by.append(status.backend)
            hit.ranks[status.backend] = rank
            hit.score += 1.0 / (RRF_K + rank)
            hit.engines.extend(e for e in raw.engines if e not in hit.engines)
            if len(raw.title) > len(hit.title):
                hit.title = raw.title
            if len(raw.snippet) > len(hit.snippet):
                hit.snippet = raw.snippet
            hit.published = hit.published or raw.published
    for hit in by_key.values():
        hit.agreement = len(hit.found_by)
        hit.score = round(hit.score, 6)
    ordered = sorted(by_key.values(), key=lambda h: (-h.score, -h.agreement, min(h.ranks.values())))
    return ordered[:limit]


def _verdict(statuses: list[BackendStatus]) -> tuple[Coverage, str]:
    failed = [s for s in statuses if s.status == "failed"]
    if len(failed) == len(statuses):
        return "failed", "no backend answered: " + "; ".join(f"{s.backend} ({s.reason})" for s in failed)
    if failed:
        return "degraded", "answered without: " + "; ".join(f"{s.backend} ({s.reason})" for s in failed)
    return "full", f"all {len(statuses)} requested backend(s) answered"


def _attach_reads(response: SearchResponse, count: int, reader: Callable[[str], dict] | None) -> None:
    """Read the top results; each keeps its own completeness verdict.

    Without an injected ``reader`` this uses OmniRead when it is installed. When it is not,
    every requested read says so (``read_unavailable``) instead of being silently skipped.
    """

    from .reading import ReaderUnavailable, omniread_reader

    if reader is None:
        try:
            reader = omniread_reader()
        except ReaderUnavailable as exc:
            response.reader = f"unavailable: {exc}"
            for hit in response.results[:count]:
                hit.read = {"status": "read_unavailable", "reason": str(exc)}
            return
    response.reader = getattr(reader, "label", "custom")
    for hit in response.results[:count]:
        try:
            hit.read = reader(hit.url)
        except Exception as exc:  # one unreadable page must not hide the others
            hit.read = {"status": "read_failed", "reason": f"{type(exc).__name__}: {str(exc)[:200]}"}


def to_dict(response: SearchResponse) -> dict:
    from dataclasses import asdict

    return asdict(response)


def render_text(response: SearchResponse) -> str:
    """Human-readable form for the CLI: coverage and failed backends come first."""

    lines = [
        f"Search: {response.query!r}" + (" (private: SearXNG only)" if response.private else ""),
        f"Search coverage: {response.search_coverage} - {response.coverage_reason}",
    ]
    for s in response.backends:
        detail = f"{s.result_count} results" if s.status == "ok" else f"FAILED: {s.reason}"
        extras = []
        if s.dropped_invalid_urls:
            extras.append(f"{s.dropped_invalid_urls} broken URL(s) dropped")
        if s.status == "ok":  # a failed backend's reason already names its engines
            extras += [f"engine {e['engine']} did not answer ({e['reason']})" for e in s.engines_unresponsive]
        suffix = f" [{'; '.join(extras)}]" if extras else ""
        lines.append(f"  {s.backend}: {s.status}, {s.latency_ms} ms, {detail}{suffix}")
    if response.reader and response.reader.startswith("unavailable"):
        lines.append(f"Reading: {response.reader}")
    lines.append("")
    for number, hit in enumerate(response.results, 1):
        lines.append(f"{number}. {hit.title or hit.url}")
        lines.append(f"   {hit.url}")
        lines.append(f"   found by {hit.agreement}: {', '.join(hit.found_by)} (score {hit.score})")
        if hit.snippet:
            lines.append(f"   {hit.snippet[:200]}")
        if hit.read is not None:
            lines.append(f"   read: {hit.read.get('status')} - {str(hit.read.get('reason', ''))[:160]}")
        lines.append("")
    if not response.results:
        lines.append("(no results)")
    return "\n".join(lines).rstrip()
