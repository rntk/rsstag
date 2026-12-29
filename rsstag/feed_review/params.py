"""Validate and normalize the parameters of a feed review run."""

from typing import Any, Dict, List, Tuple

KIND_COMPARE: str = "compare"
KIND_ASK: str = "ask"
KIND_RANK: str = "rank"
KINDS: Tuple[str, ...] = (KIND_COMPARE, KIND_ASK, KIND_RANK)

METHOD_TEXT: str = "text"
METHOD_DECISIONS: str = "decisions"
METHOD_LLM: str = "llm"
METHODS: Dict[str, Tuple[str, ...]] = {
    KIND_COMPARE: (METHOD_TEXT, METHOD_DECISIONS, METHOD_LLM),
    KIND_ASK: (METHOD_LLM,),
    KIND_RANK: (METHOD_DECISIONS, METHOD_LLM),
}

SOURCE_FEED: str = "feed"
SOURCE_CATEGORY: str = "category"

DEFAULT_LIMIT: int = 50
MAX_LIMIT: int = 300
MAX_SOURCES: int = 1000
MAX_POSTS: int = 30000
MAX_JUDGED_POSTS: int = 1000
MAX_QUERY_CHARS: int = 4000


class ReviewParamsError(ValueError):
    """The request can't be run as asked; the message is shown to the user."""


def bounded_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number: int = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _normalize_sources(raw: Any) -> List[Dict[str, str]]:
    sources: List[Dict[str, str]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        source: Dict[str, str] = {
            "kind": str(item.get("kind") or ""),
            "id": str(item.get("id") or "").strip(),
        }
        # A category can hold feeds of several providers; this narrows it to one.
        if source["kind"] == SOURCE_CATEGORY and item.get("provider"):
            source["provider"] = str(item["provider"])
        if source["kind"] not in (SOURCE_FEED, SOURCE_CATEGORY) or not source["id"]:
            continue
        if source not in sources:
            sources.append(source)
    return sources


def normalize_params(kind: str, raw: Any) -> Dict[str, Any]:
    """Canonical run parameters; raises ``ReviewParamsError`` when unusable."""
    if kind not in KINDS:
        raise ReviewParamsError("Unknown review kind")
    data: Dict[str, Any] = raw if isinstance(raw, dict) else {}
    sources: List[Dict[str, str]] = _normalize_sources(data.get("sources"))
    method: str = str(data.get("method") or METHODS[kind][0])
    limit: int = bounded_int(data.get("limit"), DEFAULT_LIMIT, 1, MAX_LIMIT)
    query: str = str(data.get("query") or "").strip()

    if method not in METHODS[kind]:
        raise ReviewParamsError(f"Unknown method for {kind}")
    if kind == KIND_COMPARE and len(sources) < 2:
        raise ReviewParamsError("Select at least two feeds or categories to compare")
    if kind == KIND_RANK and not sources:
        raise ReviewParamsError("Select at least one feed or category to rank")
    if kind != KIND_COMPARE and not query:
        raise ReviewParamsError("Enter a question or a query")
    if len(query) > MAX_QUERY_CHARS:
        raise ReviewParamsError(f"The query is longer than {MAX_QUERY_CHARS} characters")
    if kind != KIND_ASK:
        if len(sources) > MAX_SOURCES:
            raise ReviewParamsError(f"Select at most {MAX_SOURCES} feeds or categories")
        cap: int = MAX_JUDGED_POSTS if kind == KIND_RANK else MAX_POSTS
        if len(sources) * limit > cap:
            raise ReviewParamsError(
                f"That is up to {len(sources) * limit} posts; the limit is {cap}. " + (
                    f"Use at most {cap // len(sources)} posts from each source, or select fewer sources"
                )
            )

    params: Dict[str, Any] = {"sources": sources, "method": method}
    if kind != KIND_ASK:
        params["limit"] = limit
    if kind != KIND_COMPARE:
        params["query"] = query
    return params
