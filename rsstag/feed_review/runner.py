"""Run one claimed feed review and store its outcome."""

import logging
import time
from typing import Any, Dict, List, Mapping, Optional

from pymongo.database import Database

from rsstag.feed_review.agent import AgentError, ReviewAgent, Step, context_budget
from rsstag.feed_review.judging import Judge, build_judge, judge_pairs
from rsstag.feed_review.params import (
    KIND_ASK, KIND_COMPARE, KIND_RANK, METHOD_DECISIONS, METHOD_TEXT, ReviewParamsError, normalize_params,
)
from rsstag.feed_review.ranking import RankingUnavailableError, rank_sources
from rsstag.feed_review.similarity import (
    CANDIDATE_TEXT, CANDIDATE_TEXT_LARGE, MAX_MATRIX_SOURCES, SAME_TEXT, Comparison, compare_texts, summarize,
)
from rsstag.feed_review.sources import FeedCatalog, Source, load_newest
from rsstag.feed_reviews import RssTagFeedReviews
from rsstag.summary_tree.llm import SummaryLLM

PROGRESS_SECONDS: float = 2.0
_log: logging.Logger = logging.getLogger("feed_review.runner")


class ReviewSuperseded(RuntimeError):
    """The run was deleted or restarted while working."""


class FeedReviewRunner:
    def __init__(
        self, db: Database, router: Any, config: Mapping[str, Any], owner: str, settings: Dict[str, Any]
    ) -> None:
        self._db: Database = db
        self._router: Any = router
        self._config: Mapping[str, Any] = config
        self._owner: str = owner
        self._settings: Dict[str, Any] = settings
        self._store: RssTagFeedReviews = RssTagFeedReviews(db)
        self._review_id: str = ""
        self._run_id: str = ""

    def run(self, doc: Dict[str, Any]) -> None:
        """Failures end up on the review document, where the user sees them."""
        self._review_id, self._run_id = str(doc["_id"]), str(doc.get("run_id") or "")
        started: float = time.monotonic()
        try:
            kind: str = str(doc.get("kind") or "")
            params: Dict[str, Any] = normalize_params(kind, doc.get("params"))
            result: Dict[str, Any] = self._build(kind, params)
            result["seconds"] = round(time.monotonic() - started, 1)
            if not self._store.save_result(self._review_id, self._owner, self._run_id, result):
                raise ReviewSuperseded()
        except ReviewSuperseded:
            _log.info("Feed review %s was deleted or restarted; stopping", self._review_id)
        except (AgentError, RankingUnavailableError, ReviewParamsError) as exc:
            _log.warning("Feed review %s failed: %s", self._review_id, exc)
            self._store.fail(self._review_id, self._owner, self._run_id, str(exc))
        except Exception as exc:
            _log.exception("Feed review %s crashed", self._review_id)
            self._store.fail(self._review_id, self._owner, self._run_id,
                             f"Unexpected error: {exc or type(exc).__name__}")

    def _build(self, kind: str, params: Dict[str, Any]) -> Dict[str, Any]:
        catalog: FeedCatalog = FeedCatalog(self._db, self._owner)
        if kind == KIND_COMPARE:
            return self._compare(params, self._load(catalog, params, with_words=True))
        if kind == KIND_RANK:
            return self._rank(params, catalog)
        assert kind == KIND_ASK
        return self._ask(params, catalog)

    def _report(self, done: int, total: int) -> None:
        """Publish progress; also how a deleted run finds out it should stop."""
        if not self._store.set_progress(self._review_id, self._owner, self._run_id, done, total):
            raise ReviewSuperseded()

    def _load(self, catalog: FeedCatalog, params: Dict[str, Any], with_words: bool = False) -> List[Source]:
        sources: List[Source] = catalog.resolve(params["sources"])
        if len(sources) < len(params["sources"]):
            raise ReviewParamsError("Some of the selected feeds or categories no longer exist")
        reported: float = time.monotonic()
        for index, source in enumerate(sources):
            source.posts = load_newest(self._db, self._owner, source.feed_ids, params["limit"], with_words)
            if time.monotonic() - reported >= PROGRESS_SECONDS:
                reported = time.monotonic()
                self._report(index + 1, len(sources))
        return sources

    def _judge(self, method: str) -> Judge:
        try:
            return build_judge(method, self._db, self._config, self._router, self._owner, self._settings)
        except ValueError as exc:
            raise ReviewParamsError(f"The decisions API is not configured: {exc}") from exc

    # --- kinds ------------------------------------------------------------------

    def _compare(self, params: Dict[str, Any], sources: List[Source]) -> Dict[str, Any]:
        floor: float = SAME_TEXT
        if params["method"] != METHOD_TEXT:
            floor = CANDIDATE_TEXT if len(sources) <= MAX_MATRIX_SOURCES else CANDIDATE_TEXT_LARGE
        comparison: Comparison = compare_texts(sources, floor)
        verdicts: Dict[Any, bool] = {}
        judging: Optional[Dict[str, int]] = None
        if params["method"] != METHOD_TEXT:
            verdicts, judging = judge_pairs(comparison, self._judge(params["method"]), self._report)
        return {**summarize(comparison, verdicts), "judging": judging}

    def _rank(self, params: Dict[str, Any], catalog: FeedCatalog) -> Dict[str, Any]:
        sources: List[Source] = self._load(catalog, params)
        return rank_sources(sources, params["query"], self._judge(params["method"]), catalog, self._report)

    def _ask(self, params: Dict[str, Any], catalog: FeedCatalog) -> Dict[str, Any]:
        scope: set = catalog.scope(params["sources"])
        if not scope:
            raise ReviewParamsError("There are no feeds to look at")
        steps: List[Step] = []

        def on_step(step: Step) -> None:
            steps.append(step)
            if not self._store.add_step(self._review_id, self._owner, self._run_id, step.to_dict()):
                raise ReviewSuperseded()

        agent: ReviewAgent = ReviewAgent(
            self._db, self._router, self._owner, self._settings, catalog, scope, on_step,
            judge_factory=self._decisions_factory(),
            context_chars=context_budget(self._config),
            workers=SummaryLLM(self._db, self._router, self._owner, self._settings).workers,
        )
        answer: str = agent.answer(params["query"])
        return {"answer": answer, "metrics": {
            "llm_calls": agent.llm_calls, "tool_calls": len(steps), "subagents": agent.subagents}}

    def _decisions_factory(self) -> Optional[Any]:
        """Judge builder for the agent, or None when decisions can't be configured."""
        try:
            self._judge(METHOD_DECISIONS)
        except ReviewParamsError as exc:
            _log.info("Feed review agent runs without score_posts: %s", exc)
            return None
        return lambda: self._judge(METHOD_DECISIONS)
