"""Offline tests. Every network call is a recorded fixture; none reaches the network."""

from __future__ import annotations

import json
import threading
import urllib.error
from pathlib import Path
from urllib.request import Request

import pytest

from omnipoll import PACKAGE, cli, reading
from omnipoll import core as S

FIXTURES = Path(__file__).parent / "fixtures"
SEARX = (FIXTURES / "searxng_ok.json").read_text()
SEARX_DEAD = (FIXTURES / "searxng_all_failed.json").read_text()
EXA_SSE = (FIXTURES / "exa_sse.txt").read_text()
PARALLEL = (FIXTURES / "parallel_ok.json").read_text()
REDDIT_KEY = "https://www.reddit.com/r/hermesagent/comments/abc123/learning_loop"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """The default test run must never reach the network, even by accident."""

    def refuse(*args, **kwargs):
        raise AssertionError("test attempted a real network request")

    monkeypatch.setattr(S, "urlopen", refuse)


class FakeNet:
    """Routes by host like the three real services and records every request."""

    def __init__(self, **overrides):
        self.requests: list[tuple[str, str, dict, bytes | None]] = []
        self.routes = {
            "127.0.0.1:8888": lambda: S.HttpResponse(200, SEARX),
            "mcp.exa.ai": lambda: S.HttpResponse(200, EXA_SSE),
            "search.parallel.ai": lambda: S.HttpResponse(200, PARALLEL),
        }
        self.routes.update(overrides)

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append((method, url, dict(headers), body))
        host = url.split("/")[2]
        result = self.routes[host]()
        if isinstance(result, BaseException):
            raise result
        return result

    def hosts(self) -> set[str]:
        return {url.split("/")[2] for _, url, _, _ in self.requests}


def run(net, **kwargs):
    kwargs.setdefault("env", {})
    return S.search("hermes agent learning loop", http=net, **kwargs)


# --- canonicalisation ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "display"),
    [
        ("http://example.com/a/?utm_source=x&utm_medium=y&id=3", "https://example.com/a?id=3"),
        ("https://www.example.com/page/?srsltid=AfmBOo", "https://www.example.com/page"),
        ("https://example.com/#section", "https://example.com/"),
        ("https://old.reddit.com/r/x/comments/1/t/?tl=de", "https://www.reddit.com/r/x/comments/1/t"),
        ("https://example.com:443/p//q/", "https://example.com/p/q"),
        ("https://www.youtube.com/watch?v=abc&vl=it&si=zzz", "https://www.youtube.com/watch?v=abc"),
        ("https://example.com/search?tl=de", "https://example.com/search?tl=de"),  # tl= is reddit-only
    ],
)
def test_canonicalise_display_url(raw, display):
    assert S.canonicalise_url(raw)[0] == display


def test_canonical_key_joins_scheme_www_order_and_tracking():
    keys = {
        S.canonicalise_url(u)[1]
        for u in (
            "http://example.com/a?b=1&c=2",
            "https://www.example.com/a/?c=2&b=1&utm_campaign=z",
            "https://EXAMPLE.com/a?b=1&c=2#frag",
        )
    }
    assert len(keys) == 1


@pytest.mark.parametrize(
    "bad",
    [
        "http:///hermes-agent.ai/broken", "", "javascript:alert(1)",
        "ftp://example.com/x", "https://nodot/x", "not a url",
    ],
)
def test_broken_urls_are_dropped(bad):
    assert S.canonicalise_url(bad) is None


# --- backends parse their recorded replies ---------------------------------------------


def test_searxng_reports_the_captcha_engine_and_drops_the_broken_url():
    response = run(FakeNet(), backends=["searxng"])
    status = response.backends[0]
    assert status.status == "ok" and status.result_count == 7 + 1
    assert status.engines_unresponsive == [{"engine": "duckduckgo", "reason": "CAPTCHA"}]
    assert status.dropped_invalid_urls == 1
    assert all("http:///" not in hit.url for hit in response.results)
    assert "duckduckgo" in S.render_text(response) and "CAPTCHA" in S.render_text(response)


def test_exa_sse_reply_is_parsed():
    response = run(FakeNet(), backends=["exa"])
    assert response.backends[0].status == "ok"
    assert [h.url for h in response.results][:2] == [
        "https://lleg.dev/posts/hermes-agent-learning-loop",
        "https://akjamie.github.io/post/2026-05-29-self-improvement-agent-deep-dive",
    ]
    assert response.results[0].published == "2026-09-11T00:00:00.000Z"
    assert "learning loop" in response.results[0].snippet.lower()


def test_parallel_reply_is_parsed_and_markdown_links_stripped_from_snippets():
    response = run(FakeNet(), backends=["parallel"])
    assert response.backends[0].result_count == 3
    first = response.results[0]
    assert first.url == "https://hermes-agent.nousresearch.com/docs"
    assert "](" not in first.snippet


def test_exa_request_carries_objective_and_a_user_agent(monkeypatch):
    seen = {}

    class Reply:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return EXA_SSE.encode()

    def fake_urlopen(request: Request, timeout):
        seen["ua"] = request.get_header("User-agent")
        seen["body"] = json.loads(request.data)
        return Reply()

    monkeypatch.setattr(S, "urlopen", fake_urlopen)
    S.search("q text", objective="the objective", backends=["exa"], env={})
    assert seen["ua"].startswith(f"{PACKAGE}/")  # Exa answers 403 to Python's default UA
    args = seen["body"]["params"]
    assert args["name"] == "web_search_exa"
    assert args["arguments"] == {"query": "q text", "objective": "the objective", "numResults": 10}


# --- fusion ----------------------------------------------------------------------------


def test_fusion_joins_duplicates_and_ranks_agreement_first():
    response = run(FakeNet())
    assert response.search_coverage == "full"
    by_url = {h.url: h for h in response.results}
    docs = by_url["https://hermes-agent.nousresearch.com/docs"]  # searxng (utm, slash) + parallel
    assert docs.found_by == ["searxng", "parallel"] and docs.agreement == 2
    reddit = by_url[REDDIT_KEY]  # searxng http://www...?tl=de + exa https://www...
    assert reddit.found_by == ["searxng", "exa"] and reddit.agreement == 2
    urls = [h.url for h in response.results]
    assert len(urls) == len(set(urls))
    scores = [h.score for h in response.results]
    assert scores == sorted(scores, reverse=True)
    agreed = [h.agreement for h in response.results]
    assert agreed[0] == 2 and max(agreed) == 2  # agreement outranks any single-backend hit
    two_backends = response.results[0]
    assert two_backends.score == pytest.approx(sum(1 / (S.RRF_K + r) for r in two_backends.ranks.values()), abs=1e-5)


def test_limit_caps_results():
    assert len(run(FakeNet(), limit=3).results) == 3


# --- honesty: per-backend status and coverage ------------------------------------------


def test_every_backend_gets_a_status_with_latency_and_count():
    response = run(FakeNet())
    assert [s.backend for s in response.backends] == ["searxng", "exa", "parallel"]
    assert all(s.status == "ok" and s.latency_ms >= 0 for s in response.backends)
    assert [s.result_count for s in response.backends] == [8, 4, 3]


def test_one_captchad_searxng_engine_does_not_downgrade_the_verdict():
    response = run(FakeNet())
    assert response.backends[0].engines_unresponsive  # the fixture's DuckDuckGo CAPTCHA
    assert response.search_coverage == "full"


def test_an_engine_that_found_nothing_is_ok_with_zero_results():
    empty = json.dumps({"query": "x", "results": [], "unresponsive_engines": []})
    response = run(FakeNet(**{"127.0.0.1:8888": lambda: S.HttpResponse(200, empty)}), backends=["searxng"])
    assert response.backends[0].status == "ok" and response.backends[0].result_count == 0
    assert response.search_coverage == "full" and response.results == []


def test_a_failed_backend_makes_coverage_degraded_and_is_named():
    net = FakeNet(**{"mcp.exa.ai": lambda: S.HttpResponse(403, "Forbidden")})
    response = run(net)
    assert response.search_coverage == "degraded"
    exa = next(s for s in response.backends if s.backend == "exa")
    assert exa.status == "failed" and exa.reason == "HTTP 403" and exa.result_count == 0
    assert "exa (HTTP 403)" in response.coverage_reason
    assert response.results  # the other backends still answered
    assert all("exa" not in h.found_by for h in response.results)


def test_all_backends_failing_is_failed_not_an_empty_success():
    net = FakeNet(**{
        "127.0.0.1:8888": lambda: urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
        "mcp.exa.ai": lambda: S.HttpResponse(500, ""),
        "search.parallel.ai": lambda: S.HttpResponse(200, "<html>captive portal</html>"),
    })
    response = run(net)
    assert response.search_coverage == "failed" and response.results == []
    reasons = {s.backend: s.reason for s in response.backends}
    assert "unreachable" in reasons["searxng"] and "Connection refused" in reasons["searxng"]
    assert reasons["exa"] == "HTTP 500"
    assert "neither JSON nor SSE" in reasons["parallel"]


def test_searxng_with_every_engine_captchad_is_a_failed_backend():
    net = FakeNet(**{"127.0.0.1:8888": lambda: S.HttpResponse(200, SEARX_DEAD)})
    response = run(net, backends=["searxng"])
    assert response.search_coverage == "failed"
    assert "duckduckgo (CAPTCHA)" in response.backends[0].reason
    assert [e["engine"] for e in response.backends[0].engines_unresponsive] == ["duckduckgo", "google cse"]


def test_a_hung_backend_times_out_and_is_reported():
    release = threading.Event()

    def hang():
        release.wait(5)
        return S.HttpResponse(200, EXA_SSE)

    net = FakeNet(**{"mcp.exa.ai": hang})
    try:
        response = run(net, timeout=0.2)
    finally:
        release.set()
    assert response.search_coverage == "degraded"
    exa = next(s for s in response.backends if s.backend == "exa")
    assert exa.status == "failed" and exa.reason == "timeout after 0.2s"


def test_a_socket_timeout_is_reported_as_a_timeout():
    net = FakeNet(**{"mcp.exa.ai": lambda: urllib.error.URLError(TimeoutError("timed out"))})
    exa = next(s for s in run(net).backends if s.backend == "exa")
    assert exa.status == "failed" and exa.reason.startswith("timeout after")


def test_a_backend_bug_shows_as_a_failed_backend_not_a_crash():
    net = FakeNet(**{"search.parallel.ai": lambda: RuntimeError("boom")})
    response = run(net)
    assert response.search_coverage == "degraded"
    assert "RuntimeError: boom" in next(s for s in response.backends if s.backend == "parallel").reason


def test_an_unrecognised_exa_reply_fails_loudly_instead_of_returning_zero_results():
    garbage = json.dumps({"result": {"content": [{"type": "text", "text": "Something new, no blocks"}]}})
    net = FakeNet(**{"mcp.exa.ai": lambda: S.HttpResponse(200, garbage)})
    exa = next(s for s in run(net).backends if s.backend == "exa")
    assert exa.status == "failed" and "format changed" in exa.reason


def test_an_mcp_error_envelope_is_a_failure_with_its_message():
    err = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "rate limited"}})
    net = FakeNet(**{"search.parallel.ai": lambda: S.HttpResponse(200, err)})
    parallel = next(s for s in run(net).backends if s.backend == "parallel")
    assert parallel.reason == "MCP error: rate limited"


# --- private mode ----------------------------------------------------------------------


def test_private_makes_no_request_to_exa_or_parallel(monkeypatch):
    """Proven at the lowest level: the only call that reaches urlopen is the SearXNG one."""

    requested: list[str] = []

    class Reply:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return SEARX.encode()

    def fake_urlopen(request, timeout):
        requested.append(request.full_url)
        return Reply()

    monkeypatch.setattr(S, "urlopen", fake_urlopen)
    response = S.search("my private question", private=True, env={})
    assert response.private is True
    assert [b.backend for b in response.backends] == ["searxng"]
    assert len(requested) == 1 and requested[0].startswith("http://127.0.0.1:8888/search?")
    assert not any("exa.ai" in u or "parallel.ai" in u for u in requested)


def test_private_with_a_remote_backend_is_an_error_and_sends_nothing():
    net = FakeNet()
    with pytest.raises(S.SearchError, match="exa"):
        run(net, private=True, backends=["searxng", "exa"])
    assert net.requests == []


def test_searxng_url_is_configurable_through_the_environment():
    net = FakeNet(**{"search.internal:9000": lambda: S.HttpResponse(200, SEARX)})
    run(net, backends=["searxng"], env={S.SEARXNG_URL_ENV: "http://search.internal:9000/"})
    assert net.requests[0][1].startswith("http://search.internal:9000/search?q=")
    assert net.hosts() == {"search.internal:9000"}


def test_unknown_backend_and_empty_query_are_errors():
    with pytest.raises(S.SearchError, match="Unknown backend"):
        run(FakeNet(), backends=["bing"])
    with pytest.raises(S.SearchError, match="empty"):
        S.search("  ", http=FakeNet(), env={})


# --- keys ------------------------------------------------------------------------------


def test_api_keys_are_used_when_present_and_never_appear_in_the_output():
    net = FakeNet()
    response = run(net, env={"EXA_API_KEY": "exa-secret-123", "PARALLEL_API_KEY": "par-secret-456"})
    sent = {url.split("/")[2]: headers for _, url, headers, _ in net.requests}
    assert sent["mcp.exa.ai"]["x-api-key"] == "exa-secret-123"
    assert sent["search.parallel.ai"]["Authorization"] == "Bearer par-secret-456"
    dumped = json.dumps(S.to_dict(response)) + S.render_text(response)
    assert "secret-123" not in dumped and "secret-456" not in dumped


def test_no_keys_means_no_auth_headers():
    net = FakeNet()
    run(net)
    for _, _, headers, _ in net.requests:
        assert "x-api-key" not in headers and "Authorization" not in headers


# --- read-top --------------------------------------------------------------------------


def test_read_top_attaches_each_completeness_verdict_and_survives_a_failed_read():
    def reader(url: str) -> dict:
        if "nousresearch" in url:
            raise RuntimeError("render crashed")
        return {"status": "incomplete", "reason": "gap measured", "content": "..."}

    response = run(FakeNet(), read_top=3, reader=reader)
    reads = [h.read for h in response.results]
    assert all(r is not None for r in reads[:3]) and all(r is None for r in reads[3:])
    statuses = {h.url: h.read["status"] for h in response.results[:3]}
    assert set(statuses.values()) <= {"incomplete", "read_failed"}
    failed = [h for h in response.results[:3] if h.read["status"] == "read_failed"]
    assert all("render crashed" in h.read["reason"] for h in failed)
    assert json.dumps(S.to_dict(response))  # serialisable


def test_read_top_zero_reads_nothing():
    calls = []
    response = run(FakeNet(), read_top=0, reader=lambda u: calls.append(u) or {})
    assert calls == [] and all(h.read is None for h in response.results)


# --- CLI and MCP adapter ---------------------------------------------------------------


def _patch_net(monkeypatch, net):
    monkeypatch.setattr(S, "urllib_http", net)


def test_cli_search_json(monkeypatch, capsys):
    net = FakeNet()
    _patch_net(monkeypatch, net)
    monkeypatch.setenv(S.SEARXNG_URL_ENV, "http://127.0.0.1:8888")
    code = cli.main(["hermes agent learning loop", "--json", "-n", "5", "--backends", "searxng,exa"])
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    assert out["search_coverage"] == "full"
    assert [b["backend"] for b in out["backends"]] == ["searxng", "exa"]
    assert {"status", "latency_ms", "result_count", "reason"} <= set(out["backends"][0])
    assert len(out["results"]) == 5 and {"found_by", "agreement", "score"} <= set(out["results"][0])
    assert "search.parallel.ai" not in net.hosts()


def test_cli_search_private_flag(monkeypatch, capsys):
    net = FakeNet()
    _patch_net(monkeypatch, net)
    assert cli.main(["q", "--private", "--json"]) == 0
    assert net.hosts() == {"127.0.0.1:8888"}
    assert json.loads(capsys.readouterr().out)["private"] is True


def test_cli_exit_code_is_nonzero_when_nothing_answered(monkeypatch, capsys):
    net = FakeNet(**{"127.0.0.1:8888": lambda: S.HttpResponse(500, "")})
    _patch_net(monkeypatch, net)
    assert cli.main(["q", "--backends", "searxng"]) == 1
    assert "Search coverage: failed" in capsys.readouterr().out


def test_cli_invalid_combination_exits_with_a_message(monkeypatch, capsys):
    _patch_net(monkeypatch, FakeNet())
    with pytest.raises(SystemExit) as exc:
        cli.main(["q", "--private", "--backends", "exa"])
    assert exc.value.code == 1
    assert "private search sends no query" in capsys.readouterr().err


def _call_tool(**arguments):
    import asyncio

    from omnipoll.mcp_server import create_server

    server = create_server()
    result = asyncio.run(server.call_tool("web_search", arguments))
    if isinstance(result, tuple):  # (content blocks, structured output)
        return result[1]
    if isinstance(result, dict):
        return result
    return json.loads(result[0].text)


def test_mcp_server_has_one_tool_whose_description_states_the_contract():
    import asyncio

    from omnipoll.mcp_server import create_server

    tools = asyncio.run(create_server().list_tools())
    assert [tool.name for tool in tools] == ["web_search"]
    description = tools[0].description
    for must in ("search_coverage", "degraded", "failed", "OmniRead", "read_url", "private"):
        assert must in description


def test_mcp_web_search_matches_the_cli_contract(monkeypatch):
    net = FakeNet()
    _patch_net(monkeypatch, net)
    out = _call_tool(query="hermes agent learning loop", num_results=4, private=True)
    out = out.get("result", out)
    assert out["search_coverage"] == "full" and out["private"] is True
    assert [b["backend"] for b in out["backends"]] == ["searxng"]
    assert len(out["results"]) == 4
    assert net.hosts() == {"127.0.0.1:8888"}


# --- reading through OmniRead ----------------------------------------------------------


def test_read_top_without_omniread_says_so_on_every_requested_hit(monkeypatch, capsys):
    def missing():
        raise reading.ReaderUnavailable("OmniRead is not installed (omniread missing); install it")

    monkeypatch.setattr(reading, "omniread_reader", missing)
    _patch_net(monkeypatch, FakeNet())
    assert cli.main(["q", "--backends", "searxng", "--read-top", "2", "--json"]) == 0
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert out["reader"].startswith("unavailable: OmniRead is not installed")
    assert [h["read"]["status"] for h in out["results"][:2]] == ["read_unavailable"] * 2
    assert all(h["read"] is None for h in out["results"][2:])
    assert "results were not read" in captured.err


def test_omniread_reader_raises_reader_unavailable_when_the_package_is_missing(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("omniread"):
            raise ImportError("No module named 'omniread'", name="omniread")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(reading.ReaderUnavailable, match="not installed"):
        reading.omniread_reader()


def test_read_top_names_the_reader_it_used():
    def reader(url):
        return {"status": "complete", "reason": "ok"}

    reader.label = "fake 1.0"
    response = run(FakeNet(), read_top=1, reader=reader)
    assert response.reader == "fake 1.0" and response.results[0].read["status"] == "complete"


# --- entry points and release metadata ------------------------------------------------


def test_mcp_subcommand_starts_the_server_and_a_separator_searches_the_word(monkeypatch):
    from omnipoll import mcp_server

    started = []
    monkeypatch.setattr(mcp_server, "main", lambda argv: started.append(list(argv)))
    assert cli.main(["mcp", "--http", "--port", "9000"]) == 0
    assert started == [["--http", "--port", "9000"]]

    net = FakeNet()
    _patch_net(monkeypatch, net)
    assert cli.main(["--private", "--json", "--", "mcp"]) == 0
    assert started == [["--http", "--port", "9000"]]
    assert net.hosts() == {"127.0.0.1:8888"}


def test_registry_metadata_agrees_with_the_package():
    import tomllib
    from pathlib import Path

    from omnipoll import __version__

    root = Path(__file__).resolve().parents[1]
    if not (root / "server.json").exists():
        pytest.skip("server.json ships in the repository, not in the source distribution")
    server = json.loads((root / "server.json").read_text())
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    package = server["packages"][0]
    assert project["version"] == __version__ == server["version"] == package["version"]
    assert package["registryType"] == "pypi" and package["identifier"] == project["name"] == PACKAGE
    # The registry proves PyPI ownership by finding this line in the README, which PyPI shows.
    assert f"mcp-name: {server['name']}" in (root / "README.md").read_text()
    assert len(server["description"]) <= 100
