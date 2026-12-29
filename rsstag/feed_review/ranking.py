"""Rank posts and their sources by how well they meet a query."""

from typing import Any, Dict, List

from rsstag.feed_review.judging import Judge, Report
from rsstag.feed_review.similarity import percent
from rsstag.feed_review.sources import FeedCatalog, ReviewPost, Source

HIT_SCORE: float = 60.0
MAX_RANKED_POSTS: int = 200


class RankingUnavailableError(RuntimeError):
    """Nothing could be scored."""


def rank_sources(
    sources: List[Source], query: str, judge: Judge, catalog: FeedCatalog, report: Report
) -> Dict[str, Any]:
    posts: Dict[str, ReviewPost] = {post.key: post for source in sources for post in source.posts}
    scores: Dict[str, float] = judge.score(query, list(posts.values()), report) if posts else {}
    if posts and not scores:
        raise RankingUnavailableError(
            "No post could be scored. Check that the selected decisions API or LLM is reachable"
        )
    rows: List[Dict[str, Any]] = [_source_row(source, scores) for source in sources]
    rows.sort(key=lambda row: (row["score"] is None, -(row["score"] or 0.0)))
    ranked: List[ReviewPost] = sorted(
        (posts[key] for key in scores), key=lambda post: (-scores[post.key], -(post.date or 0.0))
    )
    return {
        "sources": rows,
        "posts": [
            {"pid": post.pid, "title": post.label()[:200], "feed_id": post.feed_id,
             "feed_title": catalog.title(post.feed_id), "date": post.date, "score": scores[post.key]}
            for post in ranked[:MAX_RANKED_POSTS]
        ],
        "metrics": {"posts": len(posts), "scored": len(scores), "failed": len(posts) - len(scores)},
    }


def _source_row(source: Source, scores: Dict[str, float]) -> Dict[str, Any]:
    values: List[float] = [scores[post.key] for post in source.posts if post.key in scores]
    hits: int = sum(value >= HIT_SCORE for value in values)
    return {
        "key": source.key, "kind": source.kind, "id": source.id, "title": source.title,
        "quality": source.quality, "posts": len(source.posts), "scored": len(values),
        "score": round(sum(values) / len(values), 1) if values else None,
        "hits": hits, "hits_percent": percent(hits, len(values)),
    }
