"""Feed review page (compare, ask, rank) and its JSON API."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from werkzeug.wrappers import Request, Response

from rsstag.feed_review.params import (
    DEFAULT_LIMIT, MAX_LIMIT, SOURCE_CATEGORY, SOURCE_FEED, ReviewParamsError, normalize_params,
)
from rsstag.feed_review.sources import OTHER_PROVIDER
from rsstag.feed_reviews import is_stuck
from rsstag.quality import summarize_category_quality
from rsstag.tasks import TASK_FEED_REVIEW
from rsstag.web.summary_tree import _page_context, _script_json

if TYPE_CHECKING:
    from rsstag.web.app import RSSTagApplication

log: logging.Logger = logging.getLogger("web.feed_review")


def serialize_review(doc: Dict[str, Any]) -> Dict[str, Any]:
    review: Dict[str, Any] = {
        name: doc.get(name)
        for name in ("kind", "params", "status", "progress", "error", "created_at", "steps", "result")
        if name in doc
    }
    review["id"] = str(doc["_id"])
    review["stuck"] = is_stuck(doc)
    return review


def source_tree(app: "RSSTagApplication", owner: str) -> List[Dict[str, Any]]:
    """Categories with their feeds, sorted by title, for the source picker."""
    categories: Dict[str, Dict[str, Any]] = {}
    projection: Dict[str, bool] = {
        "_id": False, "feed_id": True, "title": True, "category_id": True, "category_title": True,
        "quality": True, "provider": True,
    }
    for feed in app.feeds.get_all(owner, projection=projection):
        category_id: str = str(feed.get("category_id") or "")
        category: Dict[str, Any] = categories.setdefault(category_id, {
            "id": category_id, "title": str(feed.get("category_title") or category_id or "No category"),
            "feeds": [], "qualities": [],
        })
        quality: Dict[str, Any] = feed.get("quality") or {}
        category["qualities"].append(quality)
        category["feeds"].append({
            "id": str(feed["feed_id"]), "title": str(feed.get("title") or feed["feed_id"]),
            "quality": quality.get("score"), "posts_scored": quality.get("posts_count"),
            "provider": str(feed.get("provider") or OTHER_PROVIDER),
        })
    for category in categories.values():
        category["quality"] = (summarize_category_quality(category.pop("qualities")) or {}).get("score")
        category["feeds"].sort(key=lambda feed: feed["title"].lower())
    return sorted(categories.values(), key=lambda category: category["title"].lower())


def _enqueue(app: "RSSTagApplication", owner: str) -> bool:
    return bool(app.tasks.add_task({"user": owner, "type": TASK_FEED_REVIEW}))


def _error(app: "RSSTagApplication", message: str, status: int) -> Response:
    return app._json_response({"error": message}, status)


def on_feed_review_get(
    app: "RSSTagApplication", user: dict, rqst: Request, review_id: str = ""
) -> Response:
    """The page; ``?feed=..&category=..`` preselects sources."""
    owner: str = user["sid"]
    current: Optional[Dict[str, Any]] = None
    if review_id:
        doc: Optional[Dict[str, Any]] = app.feed_reviews.get_by_id(owner, review_id)
        if not doc:
            return Response("Review not found", status=404)
        current = serialize_review(doc)
    selected: List[Dict[str, str]] = [
        {"kind": kind, "id": value}
        for kind in (SOURCE_CATEGORY, SOURCE_FEED) for value in rqst.args.getlist(kind)
    ]
    data: Dict[str, Any] = {
        "categories": source_tree(app, owner),
        "reviews": [serialize_review(item) for item in app.feed_reviews.list_by_owner(owner)],
        "current": current,
        "selected": selected,
        "limits": {"default": DEFAULT_LIMIT, "max": MAX_LIMIT},
    }
    page: Any = app.template_env.get_template("feed-review.html")
    return Response(page.render(page_json=_script_json(data), **_page_context(app, user)), mimetype="text/html")


def on_feed_reviews_api_create_post(app: "RSSTagApplication", user: dict, rqst: Request) -> Response:
    payload: Any = rqst.get_json(silent=True)
    data: Dict[str, Any] = payload if isinstance(payload, dict) else {}
    kind: str = str(data.get("kind") or "")
    try:
        params: Dict[str, Any] = normalize_params(kind, data.get("params"))
    except ReviewParamsError as exc:
        return _error(app, str(exc), 400)
    review_id: Optional[str] = app.feed_reviews.create(user["sid"], kind, params)
    if not review_id:
        return _error(app, "Can't save the review", 500)
    if not _enqueue(app, user["sid"]):
        app.feed_reviews.delete(user["sid"], review_id)
        return _error(app, "Can't queue the review. Please try again", 500)
    return _review_response(app, user, review_id)


def _review_response(app: "RSSTagApplication", user: dict, review_id: str) -> Response:
    doc: Optional[Dict[str, Any]] = app.feed_reviews.get_by_id(user["sid"], review_id)
    if not doc:
        return _error(app, "Review not found", 404)
    return app._json_response({"data": serialize_review(doc)})


def on_feed_reviews_api_detail_get(
    app: "RSSTagApplication", user: dict, rqst: Request, review_id: str
) -> Response:
    return _review_response(app, user, review_id)


def on_feed_reviews_api_retry_post(
    app: "RSSTagApplication", user: dict, rqst: Request, review_id: str
) -> Response:
    if not app.feed_reviews.get_by_id(user["sid"], review_id):
        return _error(app, "Review not found", 404)
    if not app.feed_reviews.reset_for_retry(user["sid"], review_id):
        return _error(app, "The review is still running", 409)
    if not _enqueue(app, user["sid"]):
        return _error(app, "Can't queue the review. Please try again", 500)
    return _review_response(app, user, review_id)


def on_feed_reviews_api_delete(
    app: "RSSTagApplication", user: dict, rqst: Request, review_id: str
) -> Response:
    if not app.feed_reviews.delete(user["sid"], review_id):
        return _error(app, "Review not found", 404)
    return app._json_response({"data": "ok"})
