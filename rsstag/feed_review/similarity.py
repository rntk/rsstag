"""How much sources repeat each other, from word overlap of their posts.

Two numbers are reported because they answer different questions. *Overlap* is
the share of a source's posts that another source also carried, which decides
whether a feed is redundant. *Topic similarity* only says both write about the
same subjects.

Overlap from A to B counts only A's posts dated inside the period loaded for B
(``PERIOD_PADDING``). The newest 50 posts can span a day in one feed and a year
in another, and a post B had no chance to carry says nothing about B.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from rsstag.feed_review.sources import ReviewPost, Source

SAME_TEXT: float = 0.45  # cosine above which two posts read as the same story
CERTAIN_TEXT: float = 0.85  # near copies that need no judge
CANDIDATE_TEXT: float = 0.12  # below this a pair is not worth judging
MIN_WORDS: int = 5
PERIOD_PADDING: float = 2 * 86400.0
MIN_COMPARABLE: int = 5
REDUNDANT_PERCENT: float = 60.0
MAX_EXAMPLES: int = 10
COMMON_WORD_SHARE: float = 0.5
MIN_POSTS_FOR_COMMON_WORDS: int = 20

PairKey = Tuple[str, str]


@dataclass
class Match:
    """The post of another source closest to one post."""

    post: ReviewPost
    other: ReviewPost
    score: float

    @property
    def key(self) -> PairKey:
        first, second = sorted((self.post.key, self.other.key))
        return first, second


@dataclass
class Comparison:
    sources: List[Source]
    # (source index, other index) -> best match of each comparable post
    matches: Dict[Tuple[int, int], List[Match]] = field(default_factory=dict)
    comparable: Dict[Tuple[int, int], Set[str]] = field(default_factory=dict)
    topics: Dict[Tuple[int, int], float] = field(default_factory=dict)


def percent(part: float, total: float) -> Optional[float]:
    return round(100.0 * part / total, 1) if total else None


def _vectorize(posts: Sequence[ReviewPost]) -> Any:
    max_df: float = COMMON_WORD_SHARE if len(posts) >= MIN_POSTS_FOR_COMMON_WORDS else 1.0
    try:
        return TfidfVectorizer(
            analyzer=lambda words: words, sublinear_tf=True, max_df=max_df
        ).fit_transform([post.words for post in posts])
    except ValueError:  # every word was too common, e.g. all posts are copies
        return TfidfVectorizer(analyzer=lambda words: words, sublinear_tf=True).fit_transform(
            [post.words for post in posts]
        )


def _period(posts: Sequence[ReviewPost]) -> Optional[Tuple[float, float]]:
    dates: List[float] = [post.date for post in posts if post.date is not None]
    return (min(dates), max(dates)) if dates else None


def _in_period(post: ReviewPost, period: Optional[Tuple[float, float]]) -> bool:
    if post.date is None or period is None:
        return True
    return period[0] - PERIOD_PADDING <= post.date <= period[1] + PERIOD_PADDING


def _topic_cosine(left: Any, right: Any) -> float:
    a: Any = np.asarray(left.sum(axis=0)).ravel()
    b: Any = np.asarray(right.sum(axis=0)).ravel()
    norm: float = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b) / norm if norm else 0.0


def _best_matches(
    posts: List[ReviewPost], others: List[ReviewPost], scores: Any, period: Any
) -> Tuple[List[Match], Set[str]]:
    matches: List[Match] = []
    comparable: Set[str] = set()
    for row, post in enumerate(posts):
        if not _in_period(post, period):
            continue
        comparable.add(post.key)
        column: int = int(np.argmax(scores[row]))
        score: float = float(scores[row][column])
        if score >= CANDIDATE_TEXT:
            matches.append(Match(post, others[column], score))
    return matches, comparable


def compare_texts(sources: List[Source]) -> Comparison:
    """Closest cross-source posts and topic similarity of every source pair."""
    comparison: Comparison = Comparison(sources)
    usable: List[List[ReviewPost]] = [
        [post for post in source.posts if len(post.words) >= MIN_WORDS] for source in sources
    ]
    unique: Dict[str, ReviewPost] = {post.key: post for posts in usable for post in posts}
    if not unique:
        return comparison
    matrix: Any = _vectorize(list(unique.values()))
    rows: Dict[str, int] = {key: row for row, key in enumerate(unique)}
    vectors: List[Any] = [matrix[[rows[post.key] for post in posts]] for posts in usable]
    periods: List[Any] = [_period(posts) for posts in usable]

    for i in range(len(sources)):
        for j in range(i + 1, len(sources)):
            if not usable[i] or not usable[j]:
                continue
            scores: Any = (vectors[i] @ vectors[j].T).toarray()
            # A feed compared with its own category shares posts with it; the
            # question is whether the *rest* of the category repeats the feed.
            columns: Dict[str, int] = {post.key: column for column, post in enumerate(usable[j])}
            for row, post in enumerate(usable[i]):
                if post.key in columns:
                    scores[row, columns[post.key]] = -1.0
            for a, b, view in ((i, j, scores), (j, i, scores.T)):
                comparison.matches[(a, b)], comparison.comparable[(a, b)] = _best_matches(
                    usable[a], usable[b], view, periods[b]
                )
            comparison.topics[(i, j)] = _topic_cosine(vectors[i], vectors[j])
    return comparison


def _is_same(match: Match, verdicts: Dict[PairKey, bool]) -> bool:
    return verdicts.get(match.key, match.score >= SAME_TEXT)


def _suggest(
    sources: List[Source], covered: Dict[Tuple[int, int], Set[str]], comparable: List[Set[str]]
) -> Dict[int, int]:
    """Redundant source index -> the kept source repeating most of it.

    Greedy, worst quality first: of two feeds mirroring each other only one is
    flagged, because a flagged source no longer counts as cover for the rest.
    """
    kept: Set[int] = set(range(len(sources)))
    redundant: Dict[int, int] = {}
    while True:
        candidates: List[Tuple[float, float, int]] = []
        for index in kept:
            if len(comparable[index]) < MIN_COMPARABLE:
                continue
            repeated: Set[str] = set().union(*(covered.get((index, k), set()) for k in kept if k != index))
            share: float = percent(len(repeated), len(comparable[index])) or 0.0
            if share >= REDUNDANT_PERCENT:
                quality: Optional[float] = sources[index].quality
                candidates.append((50.0 if quality is None else quality, -share, index))
        if not candidates:
            return redundant
        index = min(candidates)[2]
        kept.discard(index)
        redundant[index] = max(kept, key=lambda k: len(covered.get((index, k), set())))


def _posts_per_day(posts: Sequence[ReviewPost]) -> Optional[float]:
    period: Optional[Tuple[float, float]] = _period(posts)
    if period is None or len(posts) < 2:
        return None
    return round(len(posts) / max(1.0, (period[1] - period[0]) / 86400.0), 2)


def _example(match: Match) -> Dict[str, Any]:
    return {
        "a": {"pid": match.post.pid, "title": match.post.label()[:200]},
        "b": {"pid": match.other.pid, "title": match.other.label()[:200]},
        "score": round(match.score * 100, 1),
    }


def _examples(first: List[Match], second: List[Match]) -> List[Dict[str, Any]]:
    """Matched posts, always with the first source's post under ``a``."""
    found: Dict[PairKey, Match] = {match.key: match for match in first}
    for match in second:
        found.setdefault(match.key, Match(match.other, match.post, match.score))
    ordered: List[Match] = sorted(found.values(), key=lambda match: -match.score)
    return [_example(match) for match in ordered[:MAX_EXAMPLES]]


def summarize(comparison: Comparison, verdicts: Optional[Dict[PairKey, bool]] = None) -> Dict[str, Any]:
    """Percentages per source and per pair; judge ``verdicts`` override the text score."""
    sources: List[Source] = comparison.sources
    same: Dict[Tuple[int, int], List[Match]] = {
        pair: [match for match in matches if _is_same(match, verdicts or {})]
        for pair, matches in comparison.matches.items()
    }
    covered: Dict[Tuple[int, int], Set[str]] = {
        pair: {match.post.key for match in matches} for pair, matches in same.items()
    }
    comparable: List[Set[str]] = [
        set().union(*(keys for (a, _), keys in comparison.comparable.items() if a == index))
        for index in range(len(sources))
    ]
    redundant: Dict[int, int] = _suggest(sources, covered, comparable)
    return {
        "sources": [
            _source_summary(index, sources, covered, comparable[index], redundant)
            for index in range(len(sources))
        ],
        "pairs": [
            _pair_summary(i, j, comparison, same, covered) for i, j in sorted(comparison.topics)
        ],
    }


def _source_summary(
    index: int, sources: List[Source], covered: Dict[Tuple[int, int], Set[str]],
    comparable: Set[str], redundant: Dict[int, int],
) -> Dict[str, Any]:
    source: Source = sources[index]
    period: Optional[Tuple[float, float]] = _period(source.posts)
    repeated: Set[str] = set().union(*(keys for (a, _), keys in covered.items() if a == index))
    verdict: str = "keep"
    if len(comparable) < MIN_COMPARABLE:
        verdict = "unknown"
    elif index in redundant:
        verdict = "redundant"
    elif 100.0 * len(repeated) >= REDUNDANT_PERCENT * len(comparable):
        verdict = "lead"  # repeated too, but by sources flagged in its favour
    return {
        "key": source.key, "kind": source.kind, "id": source.id, "title": source.title,
        "quality": source.quality, "posts": len(source.posts),
        "from": period[0] if period else None, "to": period[1] if period else None,
        "per_day": _posts_per_day(source.posts),
        "comparable": len(comparable), "repeated": len(repeated),
        "repeated_percent": percent(len(repeated), len(comparable)),
        "verdict": verdict,
        "repeated_by": sources[redundant[index]].key if index in redundant else None,
    }


def _pair_summary(
    i: int, j: int, comparison: Comparison, same: Dict[Tuple[int, int], List[Match]],
    covered: Dict[Tuple[int, int], Set[str]],
) -> Dict[str, Any]:
    total_a: int = len(comparison.comparable[(i, j)])
    total_b: int = len(comparison.comparable[(j, i)])
    count_a: int = len(covered[(i, j)])
    count_b: int = len(covered[(j, i)])
    return {
        "a": comparison.sources[i].key, "b": comparison.sources[j].key,
        "similarity": percent(count_a + count_b, total_a + total_b),
        "a_in_b": percent(count_a, total_a), "b_in_a": percent(count_b, total_b),
        "a_comparable": total_a, "b_comparable": total_b,
        "topics": round(comparison.topics[(i, j)] * 100, 1),
        "examples": _examples(same[(i, j)], same[(j, i)]),
    }
