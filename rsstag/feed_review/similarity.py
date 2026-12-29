"""How much sources repeat each other, from word overlap of their posts.

Two numbers are reported because they answer different questions. *Overlap* is
the share of a source's posts that another source also carried, which decides
whether a feed is redundant. *Topic similarity* only says both write about the
same subjects.

Overlap from A to B counts only A's posts dated inside the period loaded for B
(``PERIOD_PADDING``). The newest 50 posts can span a day in one feed and a year
in another, and a post B had no chance to carry says nothing about B.
"""

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
from scipy.sparse import csr_matrix
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from rsstag.feed_review.sources import ReviewPost, Source

SAME_TEXT: float = 0.45  # cosine above which two posts read as the same story
CERTAIN_TEXT: float = 0.85  # near copies that need no judge
CANDIDATE_TEXT: float = 0.12  # below this a pair is not worth judging
# With many sources weak candidates pile up faster than a judge can check them.
CANDIDATE_TEXT_LARGE: float = 0.3
MIN_WORDS: int = 5
PERIOD_PADDING: float = 2 * 86400.0
MIN_COMPARABLE: int = 5
REDUNDANT_PERCENT: float = 60.0
MAX_EXAMPLES: int = 10
MAX_EXAMPLES_LARGE: int = 3
MAX_MATRIX_SOURCES: int = 40  # the page shows a full matrix up to this many
MAX_LISTED_PAIRS: int = 500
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
    """Sparse on purpose: hundreds of sources make tens of thousands of pairs."""

    sources: List[Source]
    # (source index, other index) -> closest posts worth reporting or judging
    matches: Dict[Tuple[int, int], List[Match]] = field(default_factory=dict)
    # [source, other] -> how many of the source's posts fall in the other's period
    comparable: Any = None
    # per source, the posts comparable with at least one other source
    comparable_posts: List[int] = field(default_factory=list)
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


def _comparable(posts: List[ReviewPost], periods: List[Optional[Tuple[float, float]]]) -> Any:
    """[post, source]: could the source have carried the post, going by dates?"""
    low: Any = np.array([-np.inf if period is None else period[0] - PERIOD_PADDING for period in periods])
    high: Any = np.array([np.inf if period is None else period[1] + PERIOD_PADDING for period in periods])
    dates: Any = np.array([np.nan if post.date is None else post.date for post in posts])[:, None]
    return np.isnan(dates) | ((dates >= low) & (dates <= high))


def _topic_similarity(matrix: Any, offsets: Any) -> Any:
    """[source, source] cosine of the summed post vectors."""
    count: int = len(offsets) - 1
    owners: Any = np.repeat(np.arange(count), np.diff(offsets))
    grouping: Any = csr_matrix((np.ones(len(owners)), (owners, np.arange(len(owners)))),
                               shape=(count, len(owners)))
    totals: Any = normalize(grouping @ matrix)
    return (totals @ totals.T).toarray()


def compare_texts(sources: List[Source], floor: float = CANDIDATE_TEXT) -> Comparison:
    """Closest cross-source posts scoring at least ``floor``, and topic similarity.

    Works on one source against all posts at a time, so memory grows with the
    number of posts rather than with the number of source pairs.
    """
    count: int = len(sources)
    comparison: Comparison = Comparison(
        sources, comparable=np.zeros((count, count), dtype=int), comparable_posts=[0] * count)
    usable: List[List[ReviewPost]] = [
        [post for post in source.posts if len(post.words) >= MIN_WORDS] for source in sources
    ]
    filled: List[int] = [index for index, posts in enumerate(usable) if posts]
    if not filled:
        return comparison
    unique: Dict[str, ReviewPost] = {post.key: post for posts in usable for post in posts}
    vectors: Any = _vectorize(list(unique.values()))
    rows: Dict[str, int] = {key: row for row, key in enumerate(unique)}
    columns: List[ReviewPost] = [post for index in filled for post in usable[index]]
    offsets: Any = np.cumsum([0] + [len(usable[index]) for index in filled])
    matrix: Any = vectors[[rows[post.key] for post in columns]]
    periods: List[Optional[Tuple[float, float]]] = [_period(usable[index]) for index in filled]
    # A feed compared with its own category shares posts with it; the question
    # is whether the *rest* of the category repeats the feed.
    copies: Dict[str, List[int]] = {}
    for column, post in enumerate(columns):
        copies.setdefault(post.key, []).append(column)

    for position, index in enumerate(filled):
        posts: List[ReviewPost] = usable[index]
        scores: Any = (matrix[offsets[position] : offsets[position + 1]] @ matrix.T).toarray()
        for row, post in enumerate(posts):
            scores[row, copies[post.key]] = -1.0
        comparable: Any = _comparable(posts, periods)
        comparable[:, position] = False
        comparison.comparable[index, filled] = comparable.sum(axis=0)
        comparison.comparable_posts[index] = int(comparable.any(axis=1).sum())
        best: Any = np.maximum.reduceat(scores, offsets[:-1], axis=1)
        for row, other in np.argwhere(comparable & (best >= floor)):
            start: int = int(offsets[other])
            column = start + int(np.argmax(scores[row, start : offsets[other + 1]]))
            comparison.matches.setdefault((index, filled[other]), []).append(
                Match(posts[row], columns[column], float(best[row, other])))

    topics: Any = _topic_similarity(matrix, offsets)
    for i, first in enumerate(filled):
        for j in range(i + 1, len(filled)):
            comparison.topics[(first, filled[j])] = float(topics[i, j])
    return comparison


def _is_same(match: Match, verdicts: Dict[PairKey, bool]) -> bool:
    return verdicts.get(match.key, match.score >= SAME_TEXT)


def _suggest(
    sources: List[Source], covered: Dict[Tuple[int, int], Set[str]], comparable: List[int]
) -> Dict[int, int]:
    """Redundant source index -> the kept source repeating most of it.

    Greedy, worst quality first: of two feeds mirroring each other only one is
    flagged, because a flagged source no longer counts as cover for the rest.
    """
    covers: List[Dict[str, Set[int]]] = [{} for _ in sources]  # post -> kept sources repeating it
    covering: Dict[int, List[int]] = {}
    for (index, other), keys in covered.items():
        covering.setdefault(other, []).append(index)
        for key in keys:
            covers[index].setdefault(key, set()).add(other)
    kept: Set[int] = set(range(len(sources)))
    redundant: Dict[int, int] = {}
    while True:
        candidates: List[Tuple[float, float, int]] = []
        for index in kept:
            if comparable[index] < MIN_COMPARABLE:
                continue
            share: float = percent(len(covers[index]), comparable[index]) or 0.0
            if share >= REDUNDANT_PERCENT:
                quality: Optional[float] = sources[index].quality
                candidates.append((50.0 if quality is None else quality, -share, index))
        if not candidates:
            return redundant
        index = min(candidates)[2]
        kept.discard(index)
        counts: Counter = Counter(other for others in covers[index].values() for other in others)
        redundant[index] = min(counts, key=lambda other: (-counts[other], other))
        for repeated in covering.get(index, []):
            for key in covered[(repeated, index)]:
                covers[repeated][key].discard(index)
                if not covers[repeated][key]:
                    del covers[repeated][key]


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


def _examples(first: List[Match], second: List[Match], limit: int) -> List[Dict[str, Any]]:
    """Matched posts, always with the first source's post under ``a``."""
    found: Dict[PairKey, Match] = {match.key: match for match in first}
    for match in second:
        found.setdefault(match.key, Match(match.other, match.post, match.score))
    ordered: List[Match] = sorted(found.values(), key=lambda match: -match.score)
    return [_example(match) for match in ordered[:limit]]


def _reported_pairs(
    comparison: Comparison, covered: Dict[Tuple[int, int], Set[str]]
) -> List[Tuple[int, int]]:
    """Every pair of a small comparison; only the closest ones of a large one."""
    if len(comparison.sources) <= MAX_MATRIX_SOURCES:
        return sorted(comparison.topics)

    def rank(pair: Tuple[int, int]) -> Tuple[float, float]:
        return _similarity(pair, comparison, covered) or 0.0, comparison.topics[pair]

    repeated: Set[Tuple[int, int]] = {(min(pair), max(pair)) for pair, keys in covered.items() if keys}
    return sorted(repeated, key=rank, reverse=True)[:MAX_LISTED_PAIRS]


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
    repeated: List[Set[str]] = [set() for _ in sources]
    for (index, _other), keys in covered.items():
        repeated[index] |= keys
    redundant: Dict[int, int] = _suggest(sources, covered, comparison.comparable_posts)
    pairs: List[Tuple[int, int]] = _reported_pairs(comparison, covered)
    return {
        "sources": [
            _source_summary(index, sources, len(repeated[index]), comparison.comparable_posts[index], redundant)
            for index in range(len(sources))
        ],
        "pairs": [_pair_summary(pair, comparison, same, covered) for pair in pairs],
        "pairs_total": len(comparison.topics),
    }


def _source_summary(
    index: int, sources: List[Source], repeated: int, comparable: int, redundant: Dict[int, int],
) -> Dict[str, Any]:
    source: Source = sources[index]
    period: Optional[Tuple[float, float]] = _period(source.posts)
    verdict: str = "keep"
    if comparable < MIN_COMPARABLE:
        verdict = "unknown"
    elif index in redundant:
        verdict = "redundant"
    elif 100.0 * repeated >= REDUNDANT_PERCENT * comparable:
        verdict = "lead"  # repeated too, but by sources flagged in its favour
    return {
        "key": source.key, "kind": source.kind, "id": source.id, "title": source.title,
        "quality": source.quality, "posts": len(source.posts),
        "from": period[0] if period else None, "to": period[1] if period else None,
        "per_day": _posts_per_day(source.posts),
        "comparable": comparable, "repeated": repeated,
        "repeated_percent": percent(repeated, comparable),
        "verdict": verdict,
        "repeated_by": sources[redundant[index]].key if index in redundant else None,
    }


def _similarity(
    pair: Tuple[int, int], comparison: Comparison, covered: Dict[Tuple[int, int], Set[str]]
) -> Optional[float]:
    i, j = pair
    return percent(
        len(covered.get((i, j), ())) + len(covered.get((j, i), ())),
        int(comparison.comparable[i, j] + comparison.comparable[j, i]),
    )


def _pair_summary(
    pair: Tuple[int, int], comparison: Comparison, same: Dict[Tuple[int, int], List[Match]],
    covered: Dict[Tuple[int, int], Set[str]],
) -> Dict[str, Any]:
    i, j = pair
    total_a: int = int(comparison.comparable[i, j])
    total_b: int = int(comparison.comparable[j, i])
    small: bool = len(comparison.sources) <= MAX_MATRIX_SOURCES
    return {
        "a": comparison.sources[i].key, "b": comparison.sources[j].key,
        "similarity": _similarity(pair, comparison, covered),
        "a_in_b": percent(len(covered.get((i, j), ())), total_a),
        "b_in_a": percent(len(covered.get((j, i), ())), total_b),
        "a_comparable": total_a, "b_comparable": total_b,
        "topics": round(comparison.topics[pair] * 100, 1),
        "examples": _examples(same.get((i, j), []), same.get((j, i), []),
                              MAX_EXAMPLES if small else MAX_EXAMPLES_LARGE),
    }
