"""Optional bridge to OmniRead, which reads a result page and reports its completeness."""

from __future__ import annotations

import importlib.metadata
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime

INSTALL_HINT = "install OmniRead (https://github.com/ABCastor/omniread) in the same environment to read results"


class ReaderUnavailable(RuntimeError):
    """OmniRead is not installed, so result pages cannot be read here."""


def omniread_reader(*, budget: int = 2000) -> Callable[[str], dict]:
    """Return a ``url -> dict`` reader backed by OmniRead, or raise ``ReaderUnavailable``."""

    try:
        from omniread.reader import read
    except ImportError as exc:
        missing = exc.name or "omniread"
        raise ReaderUnavailable(f"OmniRead is not installed ({missing} missing); {INSTALL_HINT}") from None

    def read_page(url: str) -> dict:
        result = read(url, budget=budget, full=False, clock=lambda: datetime.now(UTC))
        return {
            "status": result.completeness.status,
            "reason": result.completeness.reason,
            "coverage": result.coverage,
            "truncated": result.truncated,
            "omitted": result.omitted,
            "tier": result.provenance.tier,
            "final_url": result.provenance.final_url,
            "approx_tokens": result.outline.total_token_count,
            "content": result.content,
            "cost_to_complete": asdict(result.cost_to_complete) if result.cost_to_complete else None,
        }

    try:
        version = importlib.metadata.version("omniread")
    except importlib.metadata.PackageNotFoundError:
        version = "unknown"
    read_page.label = f"omniread {version}"  # type: ignore[attr-defined]
    return read_page
