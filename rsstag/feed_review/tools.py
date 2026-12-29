"""Read-only tools the query agent uses to explore an owner's posts.

Every tool stays inside the run's scope (the feeds the user selected, or all of
them) and returns bounded text, so one call can't flood the model's context.
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set

from pymongo.database import Database

from rsstag.feed_review.judging import Judge
from rsstag.feed_review.params import SOURCE_CATEGORY, SOURCE_FEED, bounded_int
from rsstag.feed_review.similarity import compare_texts, summarize
from rsstag.feed_review.sources import (
    POST_PROJECTION, FeedCatalog, ReviewPost, Source, load_newest, to_post,
)
from rsstag.llm.base import ToolDefinition
from rsstag.summary_tree.filters import id_variants

SEARCH_SCAN_LIMIT: int = 3000
MAX_LIST: int = 50
MAX_SCORED: int = 100
MAX_SUBAGENT_POSTS: int = 100
MAX_LISTED_SOURCES: int = 150
SNIPPET_CHARS: int = 160
POST_PAGE_CHARS: int = 6000

_log: logging.Logger = logging.getLogger("feed_review.tools")


class ToolInputError(ValueError):
    """Bad arguments; the message goes back to the model so it can correct them."""


_IDS: Dict[str, Any] = {"type": "array", "items": {"type": "string"}}
_SOURCE_FIELDS: Dict[str, Any] = {
    "feed_ids": {**_IDS, "description": "Feed ids from list_sources. Omit for every feed in scope."},
    "category_ids": {**_IDS, "description": "Category ids from list_sources."},
}


def _schema(properties: Dict[str, Any], required: Sequence[str] = ()) -> Dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


def _limit(maximum: int, default: int) -> Dict[str, Any]:
    return {"type": "integer", "description": f"1-{maximum}, default {default}."}


@dataclass(frozen=True)
class Tool:
    definition: ToolDefinition
    run: Callable[[Mapping[str, Any]], Any]


def _strings(value: Any) -> List[str]:
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        value = [value]
    return [str(item) for item in value if str(item)] if isinstance(value, list) else []


def format_date(value: Optional[float]) -> str:
    if value is None:
        return ""
    try:
        return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


class PostTools:
    """Tool implementations bound to one owner and scope."""

    def __init__(
        self, db: Database, owner: str, catalog: FeedCatalog, scope: Set[str],
        ask_subagent: Callable[[str, List[ReviewPost]], str],
        judge_factory: Optional[Callable[[], Judge]] = None,
    ) -> None:
        self._db: Database = db
        self._owner: str = owner
        self._catalog: FeedCatalog = catalog
        self._scope: Set[str] = scope
        self._ask_subagent: Callable[[str, List[ReviewPost]], str] = ask_subagent
        self._judge_factory: Optional[Callable[[], Judge]] = judge_factory

    # --- registry -----------------------------------------------------------

    def tools(self, with_subagent: bool = True) -> Dict[str, Tool]:
        found: List[Tool] = [
            self._tool("list_sources",
                       "List feeds with their category, number of stored and unread posts, date of the "
                       "newest post and quality score (0-100, absent when not scored yet).",
                       {"title": {"type": "string", "description": "Only feeds or categories containing this."}},
                       self.list_sources),
            self._tool("list_posts", "List the newest posts with a short snippet of each.",
                       {**_SOURCE_FIELDS, "limit": _limit(MAX_LIST, 20),
                        "offset": {"type": "integer", "description": "Posts to skip, for paging."},
                        "unread_only": {"type": "boolean"}},
                       self.list_posts),
            self._tool("search_posts",
                       "Find newest posts whose title or text contains every given word "
                       "(case-insensitive substring match, so word stems work best).",
                       {"words": {"type": "string"}, **_SOURCE_FIELDS, "limit": _limit(MAX_LIST, 20)},
                       self.search_posts, ("words",)),
            self._tool("read_post", f"Read one post, {POST_PAGE_CHARS} characters at a time.",
                       {"post_id": {"type": "string"},
                        "offset": {"type": "integer", "description": "Character to start from."}},
                       self.read_post, ("post_id",)),
            self._tool("compare_sources",
                       "Measure how much feeds or categories repeat each other: percentage of posts "
                       "also carried by another source, and topic similarity.",
                       {"feed_ids": _IDS, "category_ids": _IDS, "limit": _limit(100, 50)},
                       self.compare_sources),
        ]
        if self._judge_factory is not None:
            found.append(self._tool(
                "score_posts",
                "Score posts 0-100 by how well each meets a request. Cheap and does not use your context; "
                "use it to rank or filter many posts. Give post_ids, or sources to score their newest posts.",
                {"request": {"type": "string"}, "post_ids": _IDS, **_SOURCE_FIELDS,
                 "limit": _limit(MAX_SCORED, 30)},
                self.score_posts, ("request",)))
        if with_subagent:
            found.append(self._tool(
                "ask_subagent",
                "Give a question to a separate assistant and get back only its answer, keeping your own "
                "context small. With post_ids or sources it reads those posts in full; without them it "
                "explores the posts itself. It sees nothing of this conversation, so make the question "
                "self-contained.",
                {"question": {"type": "string"}, "post_ids": _IDS, "feed_ids": _IDS, "category_ids": _IDS,
                 "limit": _limit(MAX_SUBAGENT_POSTS, 30)},
                self.ask_subagent, ("question",)))
        return {tool.definition.name: tool for tool in found}

    @staticmethod
    def _tool(name: str, description: str, properties: Dict[str, Any],
              run: Callable[[Mapping[str, Any]], Any], required: Sequence[str] = ()) -> Tool:
        return Tool(ToolDefinition(name, description, _schema(properties, required)), run)

    # --- shared lookups -----------------------------------------------------

    def _feed_ids(self, args: Mapping[str, Any]) -> List[str]:
        feeds: List[str] = _strings(args.get("feed_ids"))
        categories: List[str] = _strings(args.get("category_ids"))
        if not feeds and not categories:
            return sorted(self._scope)
        wanted: Set[str] = set(feeds)
        for category_id in categories:
            wanted.update(self._catalog.category_feed_ids(category_id))
        found: Set[str] = wanted & self._scope
        if not found:
            raise ToolInputError("None of these feed or category ids is available; see list_sources")
        return sorted(found)

    def _posts_by_id(self, post_ids: List[str]) -> List[ReviewPost]:
        docs: Iterable[Dict[str, Any]] = self._db.posts.find(
            {"owner": self._owner, "pid": {"$in": id_variants(post_ids)},
             "feed_id": {"$in": sorted(self._scope)}},
            projection=POST_PROJECTION,
        )
        found: List[ReviewPost] = [to_post(doc) for doc in docs]
        if not found:
            raise ToolInputError("No such posts; use ids from list_posts or search_posts")
        order: Dict[str, int] = {pid: index for index, pid in enumerate(post_ids)}
        return sorted(found, key=lambda post: order.get(post.pid, len(order)))

    def _select(self, args: Mapping[str, Any], maximum: int, default: int = 30) -> List[ReviewPost]:
        post_ids: List[str] = _strings(args.get("post_ids"))
        if post_ids:
            return self._posts_by_id(post_ids[:maximum])
        limit: int = bounded_int(args.get("limit"), default, 1, maximum)
        return load_newest(self._db, self._owner, self._feed_ids(args), limit)

    def _row(self, post: ReviewPost) -> Dict[str, Any]:
        row: Dict[str, Any] = {
            "post_id": post.pid, "title": post.title[:200], "feed": self._catalog.title(post.feed_id),
            "date": format_date(post.date), "read": post.read, "chars": len(post.text),
            "snippet": post.text[:SNIPPET_CHARS],
        }
        if post.quality is not None:
            row["quality"] = post.quality
        return row

    # --- tools --------------------------------------------------------------

    def list_sources(self, args: Mapping[str, Any]) -> Dict[str, Any]:
        needle: str = str(args.get("title") or "").strip().lower()
        stats: Dict[str, Dict[str, Any]] = {
            str(row["_id"]): row
            for row in self._db.posts.aggregate([
                {"$match": {"owner": self._owner, "feed_id": {"$in": sorted(self._scope)}}},
                {"$group": {"_id": "$feed_id", "posts": {"$sum": 1}, "newest": {"$max": "$unix_date"},
                            "unread": {"$sum": {"$cond": [{"$eq": ["$read", True]}, 0, 1]}}}},
            ])
        }
        rows: List[Dict[str, Any]] = []
        for feed_id in sorted(self._scope, key=lambda item: self._catalog.title(item).lower()):
            feed: Dict[str, Any] = self._catalog.feeds[feed_id]
            category: str = str(feed.get("category_title") or "")
            if needle and needle not in f"{self._catalog.title(feed_id)}\n{category}".lower():
                continue
            stat: Dict[str, Any] = stats.get(feed_id, {})
            row: Dict[str, Any] = {
                "feed_id": feed_id, "title": self._catalog.title(feed_id),
                "category_id": str(feed.get("category_id") or ""), "category": category,
                "posts": stat.get("posts", 0), "unread": stat.get("unread", 0),
                "newest": format_date(stat.get("newest")),
            }
            score: Any = (feed.get("quality") or {}).get("score")
            if score is not None:
                row["quality"] = score
            rows.append(row)
        return {"total": len(rows), "feeds": rows[:MAX_LISTED_SOURCES]}

    def list_posts(self, args: Mapping[str, Any]) -> Dict[str, Any]:
        limit: int = bounded_int(args.get("limit"), 20, 1, MAX_LIST)
        offset: int = bounded_int(args.get("offset"), 0, 0, 1_000_000)
        query: Dict[str, Any] = {"owner": self._owner, "feed_id": {"$in": self._feed_ids(args)}}
        if args.get("unread_only") is True:
            query["read"] = {"$ne": True}
        cursor: Iterable[Dict[str, Any]] = (
            self._db.posts.find(query, projection=POST_PROJECTION)
            .allow_disk_use(True).sort([("unix_date", -1), ("_id", -1)]).skip(offset).limit(limit)
        )
        return {"total": self._db.posts.count_documents(query), "offset": offset,
                "posts": [self._row(to_post(doc)) for doc in cursor]}

    def search_posts(self, args: Mapping[str, Any]) -> Dict[str, Any]:
        words: List[str] = str(args.get("words") or "").lower().split()
        if not words:
            raise ToolInputError("words is required")
        limit: int = bounded_int(args.get("limit"), 20, 1, MAX_LIST)
        # Content is stored compressed, so Mongo can't match it; scan the newest posts.
        cursor: Iterable[Dict[str, Any]] = (
            self._db.posts.find({"owner": self._owner, "feed_id": {"$in": self._feed_ids(args)}},
                                projection=POST_PROJECTION)
            .allow_disk_use(True).sort([("unix_date", -1), ("_id", -1)]).limit(SEARCH_SCAN_LIMIT)
        )
        scanned: int = 0
        oldest: Optional[float] = None
        found: List[Dict[str, Any]] = []
        for doc in cursor:
            post: ReviewPost = to_post(doc)
            scanned += 1
            oldest = post.date if post.date is not None else oldest
            text: str = f"{post.title}\n{post.text}"
            lowered: str = text.lower()
            if not all(word in lowered for word in words):
                continue
            position: int = max(0, lowered.find(words[0]) - SNIPPET_CHARS // 2)
            found.append({**self._row(post), "snippet": text[position : position + SNIPPET_CHARS]})
            if len(found) >= limit:
                break
        return {"scanned_newest_posts": scanned, "scanned_back_to": format_date(oldest),
                "stopped_at_limit": len(found) >= limit, "posts": found}

    def read_post(self, args: Mapping[str, Any]) -> Dict[str, Any]:
        post: ReviewPost = self._posts_by_id(_strings(args.get("post_id"))[:1])[0]
        offset: int = bounded_int(args.get("offset"), 0, 0, len(post.text))
        end: int = min(len(post.text), offset + POST_PAGE_CHARS)
        result: Dict[str, Any] = {
            "post_id": post.pid, "title": post.title, "feed": self._catalog.title(post.feed_id),
            "date": format_date(post.date), "text": post.text[offset:end],
        }
        if end < len(post.text):
            result["next_offset"] = end
        return result

    def compare_sources(self, args: Mapping[str, Any]) -> Dict[str, Any]:
        selected: List[Dict[str, str]] = [
            {"kind": SOURCE_CATEGORY, "id": item} for item in _strings(args.get("category_ids"))
        ] + [{"kind": SOURCE_FEED, "id": item} for item in _strings(args.get("feed_ids"))]
        sources: List[Source] = []
        for source in self._catalog.resolve(selected):
            source.feed_ids = [feed_id for feed_id in source.feed_ids if feed_id in self._scope]
            if source.feed_ids:
                sources.append(source)
        if not 2 <= len(sources) <= 20:
            raise ToolInputError("Give 2 to 20 feed or category ids from list_sources")
        limit: int = bounded_int(args.get("limit"), 50, 1, 100)
        for source in sources:
            source.posts = load_newest(self._db, self._owner, source.feed_ids, limit, with_words=True)
        summary: Dict[str, Any] = summarize(compare_texts(sources))
        titles: Dict[str, str] = {source.key: source.title for source in sources}
        return {
            "sources": [
                {"title": row["title"], "posts": row["posts"], "percent_repeated_elsewhere": row["repeated_percent"],
                 "quality": row["quality"], "posts_per_day": row["per_day"]}
                for row in summary["sources"]
            ],
            "pairs": [
                {"a": titles[pair["a"]], "b": titles[pair["b"]], "percent_of_a_in_b": pair["a_in_b"],
                 "percent_of_b_in_a": pair["b_in_a"], "topic_similarity": pair["topics"]}
                for pair in sorted(summary["pairs"], key=lambda pair: -(pair["similarity"] or 0))[:60]
            ],
        }

    def score_posts(self, args: Mapping[str, Any]) -> Dict[str, Any]:
        request: str = str(args.get("request") or "").strip()
        if not request:
            raise ToolInputError("request is required")
        posts: List[ReviewPost] = self._select(args, MAX_SCORED)
        assert self._judge_factory is not None
        scores: Dict[str, float] = self._judge_factory().score(request, posts, lambda _done, _total: None)
        if posts and not scores:
            raise ToolInputError("The decisions API is unavailable; use ask_subagent instead")
        ranked: List[ReviewPost] = sorted(
            (post for post in posts if post.key in scores), key=lambda post: -scores[post.key])
        return {
            "scored": len(scores), "not_scored": len(posts) - len(scores),
            "posts": [{"post_id": post.pid, "score": scores[post.key], "title": post.label()[:120],
                       "feed": self._catalog.title(post.feed_id)} for post in ranked],
        }

    def ask_subagent(self, args: Mapping[str, Any]) -> Dict[str, Any]:
        question: str = str(args.get("question") or "").strip()
        if not question:
            raise ToolInputError("question is required")
        given: bool = any(_strings(args.get(name)) for name in ("post_ids", "feed_ids", "category_ids"))
        posts: List[ReviewPost] = self._select(args, MAX_SUBAGENT_POSTS) if given else []
        if given and not posts:
            raise ToolInputError("These sources have no posts")
        return {"posts_read": len(posts) if given else "chosen by the subagent",
                "answer": self._ask_subagent(question, posts)}


def run_tool(tools: Mapping[str, Tool], name: str, args: Mapping[str, Any], max_chars: int) -> str:
    """JSON result, or an error the model can act on."""
    tool: Optional[Tool] = tools.get(name)
    if tool is None:
        return json.dumps({"error": f"Unknown tool {name}. Available: {', '.join(tools)}"})
    try:
        text: str = json.dumps(tool.run(args), ensure_ascii=False)
    except ToolInputError as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    if len(text) > max_chars:
        return text[:max_chars] + "\n[Cut here: too long. Ask for less, or use offset/limit.]"
    return text
