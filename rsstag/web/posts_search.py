"""Posts search page: filter posts by tags, then rank them against a reader query."""

import gzip
import json
import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, NamedTuple

from pymongo.errors import PyMongoError
from werkzeug.wrappers import Request, Response

from rsstag.decisions.client import DecisionsClient, create_decisions_client
from rsstag.posts_search.ranker import DEFAULT_WORKERS, PostsRanker

if TYPE_CHECKING:
    from rsstag.web.app import RSSTagApplication

MAX_FILTER_POSTS: int = 500
MAX_RANK_PIDS: int = 50
MAX_TAGS: int = 20
MAX_CATEGORIES: int = 50
MAX_FEEDS: int = 100
MAX_QUERY_CHARS: int = 500
READ_STATES: dict[str, bool | None] = {"unread": False, "read": True, "all": None}
LIST_PROJECTION: dict[str, bool] = {"_id": False, "content.content": False}
RANK_PROJECTION: dict[str, bool] = {
    "_id": False,
    "pid": True,
    "feed_id": True,
    "content.title": True,
    "content.content": True,
}

_log: logging.Logger = logging.getLogger("web.posts_search")


class SearchFilter(NamedTuple):
    tags: list[str]
    match_all: bool
    read: bool | None
    categories: list[str]
    feeds: list[str]


def _json(payload: dict[str, Any], status: int = 200) -> Response:
    return Response(
        json.dumps(payload, default=str), mimetype="application/json", status=status
    )


def _read_json(request: Request) -> dict[str, Any]:
    try:
        data: Any = json.loads(request.get_data(as_text=True) or "{}")
    except ValueError as exc:
        raise ValueError("Request body must be JSON") from exc
    if not isinstance(data, dict):
        raise TypeError("Request body must be a JSON object")
    return data


def _parse_strings(value: Any, name: str, limit: int) -> list[str]:
    """Stripped, de-duplicated list of non-empty strings, at most ``limit`` long."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(t, str) for t in value):
        raise ValueError(f"{name} must be a list of strings")
    items: list[str] = []
    for item in value:
        clean: str = item.strip()
        if clean and clean not in items:
            items.append(clean)
    if len(items) > limit:
        raise ValueError(f"No more than {limit} {name} are allowed")
    return items


def _parse_tags(value: Any) -> list[str]:
    return _parse_strings(value, "tags", MAX_TAGS)


def _parse_categories(value: Any) -> list[str]:
    return _parse_strings(value, "categories", MAX_CATEGORIES)


def _parse_feeds(value: Any) -> list[str]:
    return _parse_strings(value, "feeds", MAX_FEEDS)


def _parse_filter(data: Mapping[str, Any]) -> SearchFilter:
    tags: list[str] = _parse_tags(data.get("tags"))
    categories: list[str] = _parse_categories(data.get("categories"))
    feeds: list[str] = _parse_feeds(data.get("feeds"))
    mode: Any = data.get("mode", "and")
    if mode not in ("and", "or"):
        raise ValueError("mode must be 'and' or 'or'")
    read_key: Any = data.get("read", "unread")
    if read_key not in READ_STATES:
        raise ValueError("read must be 'unread', 'read' or 'all'")
    return SearchFilter(tags, mode == "and", READ_STATES[read_key], categories, feeds)


def _parse_rank(data: Mapping[str, Any]) -> tuple[str, list[str]]:
    query: Any = data.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if len(query) > MAX_QUERY_CHARS:
        raise ValueError(f"query must be at most {MAX_QUERY_CHARS} characters")
    pids: Any = data.get("pids")
    if (
        not isinstance(pids, list)
        or not pids
        or not all(isinstance(p, (str, int)) for p in pids)
    ):
        raise ValueError("pids must be a non-empty list")
    if len(pids) > MAX_RANK_PIDS:
        raise ValueError(f"No more than {MAX_RANK_PIDS} posts per request")
    return " ".join(query.split()), [str(p) for p in pids]


def _decode_lemmas(post: dict[str, Any]) -> str:
    payload: Any = post.get("lemmas")
    if not isinstance(payload, (bytes, bytearray)):
        return ""
    try:
        return gzip.decompress(payload).decode("utf-8", "replace")
    except (EOFError, OSError) as exc:
        _log.warning("Can't decode lemmas for post %s: %s", post.get("pid"), exc)
        return ""


def _feeds_by_id(
    app: "RSSTagApplication", owner: str, posts: list[dict[str, Any]]
) -> dict[Any, dict[str, Any]]:
    feeds: dict[Any, dict[str, Any]] = {}
    for post in posts:
        feed_id: Any = post.get("feed_id")
        if feed_id not in feeds:
            feed: dict[str, Any] | None = app.feeds.get_by_feed_id(owner, feed_id)
            if feed:
                feeds[feed_id] = feed
    return feeds


def _post_items(
    app: "RSSTagApplication", owner: str, posts: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Same item shape as the ``/posts/`` page so the shared post components render it."""
    feeds: dict[Any, dict[str, Any]] = _feeds_by_id(app, owner, posts)
    items: list[dict[str, Any]] = []
    for post in posts:
        feed: dict[str, Any] | None = feeds.get(post.get("feed_id"))
        if not feed:
            continue
        post["lemmas"] = _decode_lemmas(post)
        items.append(
            {
                "post": post,
                "pos": post["pid"],
                "category_title": feed["category_title"],
                "feed_title": feed["title"],
                "favicon": feed["favicon"],
            }
        )
    return items


def _build_ranker(app: "RSSTagApplication", user: dict) -> PostsRanker:
    """Raises ValueError when the decisions provider is misconfigured."""
    client: DecisionsClient = create_decisions_client(
        app.config,
        user_settings=user.get("settings"),
        provider_key="realtime_decisions",
    )
    section: Mapping[str, Any] = app.config.get("decisions", {})
    try:
        workers: int = int(section.get("posts_search_workers", DEFAULT_WORKERS))
    except (TypeError, ValueError) as exc:
        raise ValueError("decisions posts_search_workers must be an integer") from exc
    return PostsRanker(app.db, client, user["sid"], workers)


def _load_feeds(app: "RSSTagApplication", owner: str) -> list[dict[str, Any]]:
    projection: dict[str, bool] = {
        "_id": False,
        "feed_id": True,
        "title": True,
        "category_id": True,
        "category_title": True,
    }
    try:
        return list(app.feeds.get_all(owner, projection=projection))
    except PyMongoError as exc:
        _log.error("Can't load feeds for posts search: %s", exc)
        return []


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _categories(feeds: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Feed categories as ``{"id", "title"}``, sorted by title."""
    titles: dict[str, str] = {}
    for feed in feeds:
        category_id: str = _clean(feed.get("category_id"))
        if category_id and not titles.get(category_id):
            titles[category_id] = _clean(feed.get("category_title"))
    categories: list[dict[str, str]] = [
        {"id": cid, "title": title or cid} for cid, title in titles.items()
    ]
    categories.sort(key=lambda item: item["title"].lower())
    return categories


def _feed_options(feeds: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Feeds as ``{"id", "title", "category"}``, sorted by category then title."""
    options: list[dict[str, str]] = []
    for feed in feeds:
        feed_id: str = _clean(feed.get("feed_id"))
        if feed_id:
            options.append(
                {
                    "id": feed_id,
                    "title": _clean(feed.get("title")) or feed_id,
                    "category": _clean(feed.get("category_title")),
                }
            )
    options.sort(key=lambda item: (item["category"].lower(), item["title"].lower()))
    return options


def on_posts_search_get(app: "RSSTagApplication", user: dict, _: Request) -> Response:
    page: Any = app.template_env.get_template("posts-search.html")
    only_unread: bool = bool(user["settings"].get("only_unread"))
    feeds: list[dict[str, Any]] = _load_feeds(app, user["sid"])
    return Response(
        page.render(
            posts=[],
            tag="Posts search",
            group="posts-search",
            words=[],
            default_read="unread" if only_unread else "all",
            categories=_categories(feeds),
            feeds=_feed_options(feeds),
            user_settings=user["settings"],
            provider=user.get("provider", ""),
        ),
        mimetype="text/html",
    )


def _find_posts(
    app: "RSSTagApplication", owner: str, flt: SearchFilter
) -> tuple[int, list[dict[str, Any]]]:
    args: tuple = (owner, flt.tags, flt.match_all, flt.read)
    total: int = app.posts.count_by_tags_filter(*args, flt.categories, flt.feeds)
    posts: list[dict[str, Any]] = list(
        app.posts.find_by_tags_filter(
            *args,
            projection=LIST_PROJECTION,
            limit=MAX_FILTER_POSTS,
            categories=flt.categories,
            feeds=flt.feeds,
        )
    )
    return total, _post_items(app, owner, posts)


def _filter_highlight_words(
    app: "RSSTagApplication", owner: str, tags: list[str]
) -> list[str]:
    words: dict[str, None] = dict.fromkeys(tags)
    if tags:
        for doc in app.tags.get_by_tags(
            owner, tags, projection={"_id": False, "words": True}
        ):
            for surface in doc.get("words") or []:
                word: str = _clean(surface)
                if word:
                    words[word] = None
    return list(words)


def on_posts_search_filter_post(
    app: "RSSTagApplication", user: dict, request: Request
) -> Response:
    try:
        flt: SearchFilter = _parse_filter(_read_json(request))
    except (TypeError, ValueError) as exc:
        return _json({"error": str(exc)}, 400)
    owner: str = user["sid"]
    try:
        total, items = _find_posts(app, owner, flt)
        highlight_words: list[str] = _filter_highlight_words(app, owner, flt.tags)
    except PyMongoError as exc:
        _log.error("Posts search filter failed for %s: %s", flt, exc)
        return _json({"error": "Can't load posts"}, 500)
    return _json(
        {
            "data": {
                "posts": items,
                "total": total,
                "limit": MAX_FILTER_POSTS,
                "highlight_words": highlight_words,
            }
        }
    )


def on_posts_search_rank_post(
    app: "RSSTagApplication", user: dict, request: Request
) -> Response:
    try:
        query, pids = _parse_rank(_read_json(request))
    except (TypeError, ValueError) as exc:
        return _json({"error": str(exc)}, 400)
    try:
        ranker: PostsRanker = _build_ranker(app, user)
    except ValueError as exc:
        _log.warning("Posts search decisions are misconfigured: %s", exc)
        return _json({"error": "Decisions API is not configured"}, 503)
    owner: str = user["sid"]
    try:
        posts: list[dict[str, Any]] = list(
            app.posts.get_by_pids(owner, pids, RANK_PROJECTION)
        )
        feeds: dict[Any, dict[str, Any]] = _feeds_by_id(app, owner, posts)
        pairs: list[tuple[Mapping[str, Any], str]] = [
            (post, str(feeds.get(post.get("feed_id"), {}).get("title", "")))
            for post in posts
        ]
        scores, failed = ranker.rank(query, pairs)
    except PyMongoError as exc:
        _log.error("Posts search ranking failed: %s", exc)
        return _json({"error": "Can't rank posts"}, 500)
    found: set = {str(post["pid"]) for post in posts}
    missing: list[str] = [pid for pid in pids if pid not in found]
    return _json({"data": {"scores": scores, "failed": failed, "missing": missing}})
