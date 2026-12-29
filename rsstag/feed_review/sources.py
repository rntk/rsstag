"""Resolve feeds/categories to their newest posts."""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from pymongo.database import Database

from rsstag.feed_review.params import SOURCE_CATEGORY
from rsstag.quality import summarize_category_quality
from rsstag.summary_tree.filters import decode_lemmas
from rsstag.summary_tree.sources import _decode_content, html_to_text

OTHER_PROVIDER: str = "other"
_WORD_RE: re.Pattern = re.compile(r"[^\W\d_]{2,}")
POST_PROJECTION: Dict[str, bool] = {
    "pid": True, "feed_id": True, "unix_date": True, "url": True, "read": True,
    "content.title": True, "content.content": True, "quality.score": True,
}


@dataclass
class ReviewPost:
    key: str  # unique even when two providers reuse a pid
    pid: str
    feed_id: str
    title: str
    text: str
    date: Optional[float]
    read: bool = False
    quality: Optional[float] = None
    words: List[str] = field(default_factory=list)

    def label(self) -> str:
        return self.title or self.text[:100] or self.pid


@dataclass
class Source:
    key: str
    kind: str
    id: str
    title: str
    feed_ids: List[str]
    quality: Optional[float] = None
    posts: List[ReviewPost] = field(default_factory=list)


def to_post(doc: Dict[str, Any], with_words: bool = False) -> ReviewPost:
    content: Dict[str, Any] = doc.get("content") or {}
    title: str = html_to_text(str(content.get("title") or ""))
    text: str = html_to_text(_decode_content(doc))
    date: Any = doc.get("unix_date")
    score: Any = (doc.get("quality") or {}).get("score")
    words: List[str] = []
    if with_words:
        # Stemmed lemmas exist once tags are built; raw words cover fresh posts.
        words = decode_lemmas(doc) or _WORD_RE.findall(f"{title} {text}".lower())
    return ReviewPost(
        key=str(doc["_id"]),
        pid=str(doc.get("pid", "")),
        feed_id=str(doc.get("feed_id") or ""),
        title=title,
        text=text,
        date=float(date) if isinstance(date, (int, float)) else None,
        read=bool(doc.get("read")),
        quality=float(score) if isinstance(score, (int, float)) else None,
        words=words,
    )


def load_newest(
    db: Database, owner: str, feed_ids: Sequence[str], limit: int, with_words: bool = False
) -> List[ReviewPost]:
    """Newest posts of the feeds, at most ``limit``."""
    projection: Dict[str, bool] = dict(POST_PROJECTION)
    if with_words:
        projection["lemmas"] = True
    cursor: Iterable[Dict[str, Any]] = (
        db.posts.find({"owner": owner, "feed_id": {"$in": list(feed_ids)}}, projection=projection)
        .allow_disk_use(True)
        .sort([("unix_date", -1), ("_id", -1)])
        .limit(limit)
    )
    return [to_post(doc, with_words) for doc in cursor]


def _score(quality: Any) -> Optional[float]:
    value: Any = quality.get("score") if isinstance(quality, dict) else None
    return float(value) if isinstance(value, (int, float)) else None


def feed_provider(feed: Dict[str, Any]) -> str:
    """Provider of a feed, named like the page's OTHER_PROVIDER when unknown."""
    return str(feed.get("provider") or OTHER_PROVIDER)


class FeedCatalog:
    """All feeds of an owner, looked up by feed or category id."""

    def __init__(self, db: Database, owner: str) -> None:
        self.feeds: Dict[str, Dict[str, Any]] = {
            str(feed["feed_id"]): feed
            for feed in db.feeds.find(
                {"owner": owner},
                projection={"_id": False, "feed_id": True, "title": True, "category_id": True,
                            "category_title": True, "quality": True, "provider": True},
            )
            if feed.get("feed_id")
        }

    def title(self, feed_id: str) -> str:
        return str((self.feeds.get(feed_id) or {}).get("title") or feed_id)

    def category_feed_ids(self, category_id: str, provider: str = "") -> List[str]:
        """Feeds of a category, optionally only those of one provider."""
        return [
            feed_id for feed_id, feed in self.feeds.items()
            if str(feed.get("category_id") or "") == category_id
            and (not provider or feed_provider(feed) == provider)
        ]

    def resolve(self, selected: Sequence[Dict[str, str]]) -> List[Source]:
        """Selected sources that still exist, in selection order."""
        resolved: List[Source] = []
        for item in selected:
            key: str = f"{item['kind']}:{item['id']}"
            provider: str = item.get("provider", "")
            if item["kind"] == SOURCE_CATEGORY:
                feed_ids: List[str] = self.category_feed_ids(item["id"], provider)
                if not feed_ids:
                    continue
                title: str = str(self.feeds[feed_ids[0]].get("category_title") or item["id"])
                if provider:
                    key = f"{key}@{provider}"
                    title = f"{title} ({provider})"
                quality: Any = summarize_category_quality(
                    self.feeds[feed_id].get("quality") or {} for feed_id in feed_ids
                )
            elif item["id"] in self.feeds:
                feed_ids = [item["id"]]
                title = self.title(item["id"])
                quality = self.feeds[item["id"]].get("quality")
            else:
                continue
            resolved.append(Source(key, item["kind"], item["id"], title, feed_ids, _score(quality)))
        return resolved

    def scope(self, selected: Sequence[Dict[str, str]]) -> Set[str]:
        """Feed ids covered by the selection; every feed when nothing is selected."""
        if not selected:
            return set(self.feeds)
        return {feed_id for source in self.resolve(selected) for feed_id in source.feed_ids}
