"""Cached, parallel relevance ranking of posts through the decisions API.

One request per post (each post is its own state). Answers are cached per
owner, model, question wording and post, so repeating a query never repeats
API calls. A failed call is reported as a failure, never as a low score.
"""

import gzip
import hashlib
import json
import logging
import time
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pymongo.database import Database
from pymongo.errors import PyMongoError

from rsstag.decisions.client import DecisionsClient, DecisionsError
from rsstag.decisions.models import DecisionResponse, NoulQuestion
from rsstag.posts_search.questions import QUESTION_NAME, post_matches_query
from rsstag.snippets import strip_html_markup

CACHE_COLLECTION: str = "posts_search_ranks"
DEFAULT_WORKERS: int = 8
MAX_TEXT_CHARS: int = 6000
MIN_TEXT_CHARS: int = 500
CHARS_PER_TOKEN: int = 3
PROMPT_TOKENS_RESERVE: int = 300

_log: logging.Logger = logging.getLogger("posts_search.ranker")


def prepare_ranks_cache(db: Database) -> None:
    try:
        db[CACHE_COLLECTION].create_index(
            [("owner", 1), ("question_hash", 1), ("pid", 1)], unique=True
        )
    except PyMongoError as exc:
        _log.warning("Can't create posts search ranks index: %s", exc)


def text_limit(max_context_tokens: int) -> int:
    """Characters of post text that fit the provider's configured context budget."""
    if max_context_tokens <= 0:
        return MAX_TEXT_CHARS
    budget: int = (max_context_tokens - PROMPT_TOKENS_RESERVE) * CHARS_PER_TOKEN
    return max(MIN_TEXT_CHARS, min(MAX_TEXT_CHARS, budget))


def post_text(post: Mapping[str, Any], limit: int) -> str:
    content: Any = (post.get("content") or {}).get("content")
    raw: str = ""
    if isinstance(content, (bytes, bytearray)):
        try:
            raw = gzip.decompress(content).decode("utf-8", "replace")
        except OSError as exc:
            _log.warning("Can't decompress post %s content: %s", post.get("pid"), exc)
    elif isinstance(content, str):
        raw = content
    text: str = " ".join(strip_html_markup(raw).split())
    return text[:limit]


def post_state(post: Mapping[str, Any], feed_title: str, limit: int) -> dict[str, Any]:
    title: str = str((post.get("content") or {}).get("title") or "")
    return {
        "post": {
            "title": " ".join(strip_html_markup(title).split()),
            "feed": feed_title,
            "text": post_text(post, limit),
        }
    }


class PostsRanker:
    """Score posts against one query; returns percents and the pids that failed."""

    def __init__(
        self,
        db: Database,
        client: DecisionsClient,
        owner: str,
        workers: int = DEFAULT_WORKERS,
    ) -> None:
        self._db: Database = db
        self._client: DecisionsClient = client
        self._owner: str = owner
        self._workers: int = max(1, workers)
        self._limit: int = text_limit(client.max_context_tokens)

    def question_hash(self, query: str) -> str:
        question: NoulQuestion = post_matches_query(query)
        payload: dict[str, Any] = {
            "model": self._client.model,
            "question": question.model_dump(exclude_none=True),
            "text_limit": self._limit,
        }
        raw: str = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def cached_scores(self, query_hash: str, pids: Iterable[str]) -> dict[str, float]:
        try:
            docs: Iterable[dict[str, Any]] = self._db[CACHE_COLLECTION].find(
                {
                    "owner": self._owner,
                    "question_hash": query_hash,
                    "pid": {"$in": list(pids)},
                },
                projection={"pid": True, "score": True},
            )
            return {str(doc["pid"]): float(doc["score"]) for doc in docs}
        except PyMongoError as exc:
            _log.warning("Can't read posts search ranks cache: %s", exc)
            return {}

    def rank(
        self, query: str, posts: list[tuple[Mapping[str, Any], str]]
    ) -> tuple[dict[str, float], list[str]]:
        """``posts`` are (post, feed title) pairs; scores are percents 0..100."""
        query_hash: str = self.question_hash(query)
        pids: list[str] = [str(post["pid"]) for post, _ in posts]
        scores: dict[str, float] = self.cached_scores(query_hash, pids)
        missing: list[tuple[Mapping[str, Any], str]] = [
            item for item in posts if str(item[0]["pid"]) not in scores
        ]
        failed: list[str] = []
        if not missing:
            return scores, failed
        question: NoulQuestion = post_matches_query(query)
        with ThreadPoolExecutor(max_workers=min(self._workers, len(missing))) as pool:
            results: list[float | None] = list(
                pool.map(lambda item: self._ask(question, item[0], item[1]), missing)
            )
        for (post, _), score in zip(missing, results):
            pid: str = str(post["pid"])
            if score is None:
                failed.append(pid)
                continue
            scores[pid] = score
            self._store(query_hash, query, pid, score)
        return scores, failed

    def _ask(
        self, question: NoulQuestion, post: Mapping[str, Any], feed_title: str
    ) -> float | None:
        state: dict[str, Any] = post_state(post, feed_title, self._limit)
        try:
            response: DecisionResponse = self._client.call(
                state, {QUESTION_NAME: question}
            )
        except DecisionsError as exc:
            _log.warning(
                "Posts search decisions call failed for post %s: %s",
                post.get("pid"),
                exc,
            )
            return None
        answer: Any = response.answers.get(QUESTION_NAME)
        if answer is None or answer.type != "noul":
            _log.warning("Posts search got no noul answer for post %s", post.get("pid"))
            return None
        return round(float(answer.noul) * 100.0, 2)

    def _store(self, query_hash: str, query: str, pid: str, score: float) -> None:
        try:
            self._db[CACHE_COLLECTION].update_one(
                {"owner": self._owner, "question_hash": query_hash, "pid": pid},
                {"$set": {"score": score, "query": query, "created_at": time.time()}},
                upsert=True,
            )
        except PyMongoError as exc:
            _log.warning("Can't store posts search rank: %s", exc)
