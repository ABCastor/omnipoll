"""Web search for agents that reports which engines answered."""

PACKAGE = "omnipoll"
__version__ = "0.1.0"

from .core import SearchError, SearchResponse, search, to_dict  # noqa: E402

__all__ = ["PACKAGE", "SearchError", "SearchResponse", "__version__", "search", "to_dict"]
