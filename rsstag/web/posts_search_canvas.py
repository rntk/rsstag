"""Canvas view of posts search results: posts with their topic cards on the side.

The search itself (filter + rank) runs through the posts search API; this module
renders the page, builds canvas data for one page of result pids and queues topic
generation for the posts that have none yet.
"""

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from pymongo.errors import PyMongoError
from werkzeug.wrappers import Request, Response

from rsstag.tasks import SCOPE_MODE_POSTS, TASK_POST_GROUPING
from rsstag.web.posts import _build_canvas_post
from rsstag.web.posts_search import (
    _categories,
    _feed_options,
    _json,
    _load_feeds,
    _read_json,
)

if TYPE_CHECKING:
    from rsstag.web.app import RSSTagApplication

MAX_CANVAS_PIDS: int = 100
TOPICS_READY: str = "ready"
TOPICS_PENDING: str = "pending"
TOPICS_MISSING: str = "missing"
TOPICS_FAILED: str = "failed"
CANVAS_PROJECTION: dict[str, bool] = {
    "_id": False,
    "pid": True,
    "url": True,
    "read": True,
    "feed_id": True,
    "grouping": True,
    "content.title": True,
}
FEED_PROJECTION: dict[str, bool] = {"feed_id": True, "title": True, "local_url": True}

_log: logging.Logger = logging.getLogger("web.posts_search_canvas")


def _parse_pids(data: Mapping[str, Any]) -> list[str]:
    pids: Any = data.get("pids")
    if not isinstance(pids, list) or not all(isinstance(p, (str, int)) for p in pids):
        raise ValueError("pids must be a list")
    if len(pids) > MAX_CANVAS_PIDS:
        raise ValueError(f"No more than {MAX_CANVAS_PIDS} posts per request")
    unique: dict[str, None] = {str(pid): None for pid in pids if str(pid)}
    return list(unique)


def _load_posts(
    app: "RSSTagApplication", owner: str, pids: list[str]
) -> list[dict[str, Any]]:
    """Posts in ``pids`` order; unknown pids are skipped."""
    found: dict[str, dict[str, Any]] = {
        str(post["pid"]): post
        for post in app.posts.get_by_pids(owner, list(pids), CANVAS_PROJECTION)
    }
    return [found[pid] for pid in pids if pid in found]


def _feeds_by_id(
    app: "RSSTagApplication", owner: str, posts: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    feed_ids: list[str] = list(
        {str(post["feed_id"]) for post in posts if post.get("feed_id")}
    )
    if not feed_ids:
        return {}
    feeds: Any = app.feeds.get_by_feed_ids(owner, feed_ids, FEED_PROJECTION)
    return {str(feed["feed_id"]): feed for feed in feeds}


def topics_status(
    post: Mapping[str, Any], built: Mapping[str, Any], pending: set[str]
) -> str:
    """``ready`` with topics, ``failed`` when grouping ran without any, else queue state."""
    if built.get("groups") and built.get("sentences"):
        return TOPICS_READY
    if "grouping" in post:
        return TOPICS_FAILED
    return TOPICS_PENDING if str(post["pid"]) in pending else TOPICS_MISSING


def _canvas_posts(
    app: "RSSTagApplication", user: dict, pids: list[str]
) -> list[dict[str, Any]]:
    owner: str = user["sid"]
    posts: list[dict[str, Any]] = _load_posts(app, owner, pids)
    feeds: dict[str, dict[str, Any]] = _feeds_by_id(app, owner, posts)
    pending: set[str] = app.tasks.get_pending_grouping_post_ids(owner, pids)
    items: list[dict[str, Any]] = []
    for post in posts:
        built: dict[str, Any] = _build_canvas_post(app, user, post, feeds_by_id=feeds)
        built["topics_status"] = topics_status(post, built, pending)
        items.append(built)
    return items


def _missing_topics_pids(
    app: "RSSTagApplication", user: dict, pids: list[str]
) -> list[str]:
    return [
        str(post["post_id"])
        for post in _canvas_posts(app, user, pids)
        if post["topics_status"] == TOPICS_MISSING
    ]


def _queue_grouping(app: "RSSTagApplication", user: dict, pids: list[str]) -> None:
    """Raises RuntimeError when the task can't be queued."""
    added: Any = app.tasks.add_task(
        {
            "user": user["sid"],
            "type": TASK_POST_GROUPING,
            "host": app.config["settings"]["host_name"],
            "provider": user.get("provider", ""),
            "data": [],
            "scope": {"mode": SCOPE_MODE_POSTS, "post_ids": pids},
        }
    )
    if not added:
        raise RuntimeError("Unable to enqueue post grouping")


def on_posts_search_canvas_get(
    app: "RSSTagApplication", user: dict, _: Request
) -> Response:
    page: Any = app.template_env.get_template("posts-search-canvas.html")
    only_unread: bool = bool(user["settings"].get("only_unread"))
    feeds: list[dict[str, Any]] = _load_feeds(app, user["sid"])
    return Response(
        page.render(
            default_read="unread" if only_unread else "all",
            categories=_categories(feeds),
            feeds=_feed_options(feeds),
            user_settings=user["settings"],
            provider=user.get("provider", ""),
        ),
        mimetype="text/html",
    )


def on_posts_search_canvas_posts_post(
    app: "RSSTagApplication", user: dict, request: Request
) -> Response:
    try:
        pids: list[str] = _parse_pids(_read_json(request))
    except (TypeError, ValueError) as exc:
        return _json({"error": str(exc)}, 400)
    try:
        posts: list[dict[str, Any]] = _canvas_posts(app, user, pids)
    except PyMongoError as exc:
        _log.error("Posts search canvas failed for %s pids: %s", len(pids), exc)
        return _json({"error": "Can't load posts topics"}, 500)
    return _json({"data": {"posts": posts}})


def on_posts_search_topics_post(
    app: "RSSTagApplication", user: dict, request: Request
) -> Response:
    """Queue one grouping task for every given post that has no topics and no task yet."""
    try:
        pids: list[str] = _parse_pids(_read_json(request))
    except (TypeError, ValueError) as exc:
        return _json({"error": str(exc)}, 400)
    try:
        missing: list[str] = _missing_topics_pids(app, user, pids)
        if missing:
            _queue_grouping(app, user, missing)
    except (PyMongoError, RuntimeError) as exc:
        _log.error("Can't queue topics for %s posts: %s", len(pids), exc)
        return _json({"error": "Can't start topics generation"}, 500)
    return _json({"data": {"queued": missing}})
