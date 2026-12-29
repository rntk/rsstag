"""Feed review logic that needs no database: similarity, judging, params and the agent loop."""

import json
import unittest
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

from rsstag.decisions.models import NoulAnswer, ScoreAnswer
from rsstag.feed_review.agent import AgentError, DROPPED, ReviewAgent
from rsstag.feed_review.judging import (
    SCORE_LEVELS, DecisionsJudge, Judge, LLMJudge, _decode_same, _decode_scores, judge_pairs,
)
from rsstag.feed_review.params import ReviewParamsError, normalize_params
from rsstag.feed_review.ranking import RankingUnavailableError, rank_sources
from rsstag.feed_review.similarity import compare_texts, summarize
from rsstag.feed_review.sources import ReviewPost, Source
from rsstag.llm.anthropic import Anthropic
from rsstag.llm.base import LLMResponse, ToolCall

DAY: float = 86400.0
STORIES: List[str] = [
    "rocket launch reaches orbit after delayed countdown florida",
    "central bank raises interest rates fighting inflation again",
    "football club wins championship final penalty shootout madrid",
    "researchers discover ancient temple beneath desert sand egypt",
    "phone maker unveils folding screen camera battery upgrade",
    "volcano eruption closes airport iceland flights cancelled",
    "parliament passes privacy law regulating facial recognition",
    "novel wins literary prize translated author ceremony stockholm",
]


def post(key: str, text: str, day: float = 0.0) -> ReviewPost:
    return ReviewPost(key=key, pid=key, feed_id="f", title=text[:30], text=text,
                      date=1_700_000_000 + day * DAY, words=text.split())


def source(name: str, posts: List[ReviewPost], quality: Optional[float] = None) -> Source:
    return Source(f"feed:{name}", "feed", name, name.upper(), [name], quality, posts)


def by_key(summary: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {row["id"]: row for row in summary["sources"]}


class TestSimilarity(unittest.TestCase):
    def test_overlap_is_directional(self) -> None:
        small = source("a", [post(f"a{i}", STORIES[i], i) for i in range(4)])
        large = source("b", [post(f"b{i}", STORIES[i], i) for i in range(8)])
        pair = summarize(compare_texts([small, large]))["pairs"][0]
        self.assertEqual(pair["a_in_b"], 100.0)
        # b's posts from days 6 and 7 fall outside a's period, so 4 of 6 count.
        self.assertEqual((pair["b_in_a"], pair["b_comparable"]), (66.7, 6))
        self.assertEqual(pair["examples"][0]["a"]["pid"][1:], pair["examples"][0]["b"]["pid"][1:])

    def test_posts_outside_the_shared_period_are_not_held_against_a_feed(self) -> None:
        recent = source("a", [post(f"a{i}", STORIES[i], 100 + i / 10) for i in range(6)])
        archive = source("b", [post(f"b{i}", STORIES[i], i) for i in range(6)])
        summary = summarize(compare_texts([recent, archive]))
        self.assertIsNone(summary["pairs"][0]["similarity"])
        self.assertEqual(by_key(summary)["a"]["verdict"], "unknown")

    def test_only_one_of_two_mirrors_is_redundant_and_it_is_the_worse_one(self) -> None:
        good = source("a", [post(f"a{i}", STORIES[i], i) for i in range(8)], quality=80)
        bad = source("b", [post(f"b{i}", STORIES[i], i) for i in range(8)], quality=30)
        rows = by_key(summarize(compare_texts([good, bad])))
        self.assertEqual((rows["a"]["verdict"], rows["b"]["verdict"]), ("lead", "redundant"))
        self.assertEqual(rows["b"]["repeated_by"], "feed:a")
        self.assertEqual(rows["a"]["repeated_percent"], 100.0)

    def test_feed_inside_a_compared_category_is_not_its_own_duplicate(self) -> None:
        own = [post(f"a{i}", STORIES[i], i) for i in range(4)]
        rest = [post(f"b{i}", STORIES[i + 4], i) for i in range(4)]
        rows = by_key(summarize(compare_texts([source("a", own), source("c", own + rest)])))
        self.assertEqual(rows["a"]["repeated"], 0)

    def test_large_comparison_lists_only_repeating_pairs(self) -> None:
        sources = [
            source(str(n), [post(f"{n}-{i}", f"{STORIES[i]} only{n}x{i} own{n}y{i} my{n}z{i}" if n < 2 else
                                 " ".join(f"w{n}q{i}r{k}" for k in range(8)), i) for i in range(6)])
            for n in range(45)
        ]
        summary = summarize(compare_texts(sources))
        self.assertEqual(len(summary["sources"]), 45)
        self.assertEqual([(p["a"], p["b"]) for p in summary["pairs"]], [("feed:0", "feed:1")])
        self.assertEqual(summary["pairs_total"], 45 * 44 // 2)
        self.assertLessEqual(len(summary["pairs"][0]["examples"]), 3)
        self.assertEqual(by_key(summary)["1"]["verdict"], "lead")
        self.assertEqual(by_key(summary)["0"]["repeated_by"], "feed:1")

    def test_undated_posts_are_always_comparable(self) -> None:
        dated = source("a", [post(f"a{i}", STORIES[i], i) for i in range(6)])
        undated = source("b", [post(f"b{i}", STORIES[i]) for i in range(6)])
        for item in undated.posts:
            item.date = None
        self.assertEqual(summarize(compare_texts([dated, undated]))["pairs"][0]["similarity"], 100.0)

    def test_empty_sources(self) -> None:
        summary = summarize(compare_texts([source("a", []), source("b", [])]))
        self.assertEqual(summary["pairs"], [])
        self.assertIsNone(by_key(summary)["a"]["repeated_percent"])

    def test_verdicts_override_text_score(self) -> None:
        a = source("a", [post("a0", STORIES[0])])
        b = source("b", [post("b0", STORIES[0])])
        comparison = compare_texts([a, b])
        self.assertEqual(summarize(comparison, {("a0", "b0"): False})["pairs"][0]["similarity"], 0.0)


class TestJudging(unittest.TestCase):
    def _comparison(self) -> Any:
        a = source("a", [post("a0", STORIES[0]), post("a1", STORIES[1]), post("a2", STORIES[2])])
        b = source("b", [post("b0", STORIES[0]),
                         post("b1", "central bank raises concerns about housing market bubble"),
                         post("b2", STORIES[5])])
        return compare_texts([a, b])

    def test_only_uncertain_pairs_are_judged_and_failures_are_counted(self) -> None:
        judge = MagicMock(spec=Judge)
        judge.same_story.return_value = {}
        verdicts, counts = judge_pairs(self._comparison(), judge, lambda *_: None)
        keys = [match.key for match in judge.same_story.call_args.args[0]]
        self.assertEqual(keys, [("a1", "b1")])
        self.assertEqual((verdicts, counts["failed"], counts["judged"]), ({}, 1, 0))

    def test_decisions_judge_skips_failed_answers(self) -> None:
        backend = MagicMock()
        backend.ask_many.return_value = [
            {"fit": ScoreAnswer(type="score", score=3, confidence=1, legend={}, probabilities={})}, None]
        scores = DecisionsJudge(backend).score("x", [post("a", "t"), post("b", "t")], lambda *_: None)
        self.assertEqual(scores, {"a": 75.0})

    def test_decisions_same_story_threshold(self) -> None:
        backend = MagicMock()
        backend.ask_many.return_value = [{"same": NoulAnswer(type="noul", noul=0.9)}]
        matches = self._comparison().matches[(0, 1)][1:2]
        self.assertEqual(DecisionsJudge(backend).same_story(matches, lambda *_: None), {("a1", "b1"): True})

    def test_llm_judge_scores_in_batches(self) -> None:
        llm = MagicMock(workers=2)
        llm.ask.side_effect = lambda prompt, accept: json.dumps({"scores": {"0": 4, "1": 0, "99": 4}})
        posts = [post(str(i), "t") for i in range(10)]
        scores = LLMJudge(llm).score("x", posts, lambda *_: None)
        self.assertEqual(scores, {"0": 100.0, "1": 0.0, "8": 100.0, "9": 0.0})

    def test_decoders_reject_junk(self) -> None:
        self.assertEqual(_decode_same("OpenAI error 500", 3), {})
        self.assertEqual(_decode_same('{"same":[0,7,"x"],"different":[1]}', 3), {0: True, 1: False})
        self.assertEqual(_decode_scores('{"scores":{"0":9,"1":true,"2":"3"}}', 3), {0: 100.0})

    def test_rank_orders_and_reports_failures(self) -> None:
        judge = MagicMock(spec=Judge)
        judge.score.return_value = {"a0": 20.0, "b0": 90.0}
        sources = [source("a", [post("a0", "x"), post("a1", "x")]), source("b", [post("b0", "x")])]
        catalog = MagicMock()
        catalog.title.return_value = "F"
        result = rank_sources(sources, "q", judge, catalog, lambda *_: None)
        self.assertEqual([row["id"] for row in result["sources"]], ["b", "a"])
        self.assertEqual([row["pid"] for row in result["posts"]], ["b0", "a0"])
        self.assertEqual(result["metrics"], {"posts": 3, "scored": 2, "failed": 1})
        judge.score.return_value = {}
        with self.assertRaises(RankingUnavailableError):
            rank_sources(sources, "q", judge, catalog, lambda *_: None)

    def test_score_levels_fit_the_decisions_limit(self) -> None:
        self.assertLessEqual(len(SCORE_LEVELS), 10)


class TestParams(unittest.TestCase):
    A: Dict[str, str] = {"kind": "feed", "id": "a"}
    B: Dict[str, str] = {"kind": "category", "id": "b"}

    def test_normalizes(self) -> None:
        params = normalize_params("compare", {"sources": [self.A, self.A, self.B, {"kind": "x", "id": "1"}, 5],
                                              "limit": "9999"})
        self.assertEqual(params, {"sources": [self.A, self.B], "method": "text", "limit": 300})

    def test_rejects_unusable_requests(self) -> None:
        many = [{"kind": "feed", "id": str(i)} for i in range(20)]
        with self.assertRaisesRegex(ReviewParamsError, "at most 50 posts"):
            normalize_params("rank", {"query": "q", "sources": many, "limit": 300})
        for kind, data in (
            ("nope", {}), ("compare", {"sources": [self.A]}), ("ask", {"query": " "}),
            ("rank", {"query": "q"}), ("compare", {"sources": [self.A, self.B], "method": "magic"}),
            ("ask", {"query": "x" * 5000}), ("rank", {"query": "q", "sources": many, "limit": 300}),
        ):
            with self.subTest(kind=kind, data=str(data)[:60]), self.assertRaises(ReviewParamsError):
                normalize_params(kind, data)

    def test_hundreds_of_sources_can_be_compared(self) -> None:
        sources = [{"kind": "feed", "id": str(i)} for i in range(500)]
        self.assertEqual(len(normalize_params("compare", {"sources": sources})["sources"]), 500)

    def test_only_categories_carry_a_provider(self) -> None:
        params = normalize_params("ask", {"query": "q", "sources": [
            {**self.A, "provider": "x"}, {**self.B, "provider": "x"}, self.B]})
        self.assertEqual(params["sources"], [self.A, {**self.B, "provider": "x"}, self.B])

    def test_ask_needs_no_sources(self) -> None:
        self.assertEqual(normalize_params("ask", {"query": "q"})["sources"], [])


def call(name: str, **args: Any) -> LLMResponse:
    return LLMResponse(tool_calls=(ToolCall(name=name, arguments=args, id=None),))


class FakeRouter:
    def __init__(self, script: List[Any], completion: str = "note") -> None:
        self.script: List[Any] = list(script)
        self.completion: str = completion
        self.prompts: List[str] = []
        self.histories: List[List[Dict[str, Any]]] = []
        self.kwargs: List[Dict[str, Any]] = []

    def call_with_tools(self, settings: Any, user_msgs: Any, tools: Any, **kwargs: Any) -> LLMResponse:
        self.histories.append([dict(message) for message in kwargs["messages"]])
        self.kwargs.append({"tools": [tool.name for tool in tools], **kwargs})
        item: Any = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        return item

    def call(self, settings: Any, msgs: List[str], **kwargs: Any) -> str:
        self.prompts.append(msgs[0])
        return self.completion


class TestAgent(unittest.TestCase):
    def _agent(self, router: FakeRouter, context_chars: int = 60000) -> ReviewAgent:
        self.steps: List[Any] = []
        catalog = MagicMock(feeds={"f": {}})
        catalog.title.return_value = "Feed"
        return ReviewAgent(MagicMock(), router, "u", {}, catalog, {"f"}, self.steps.append,
                           context_chars=context_chars)

    def test_tool_result_reaches_the_model_in_openai_format(self) -> None:
        router = FakeRouter([call("nope", x=1), LLMResponse(content="done")])
        self.assertEqual(self._agent(router).answer("q"), "done")
        assistant, tool = router.histories[1][-2:]
        self.assertEqual(assistant["tool_calls"][0]["id"], tool["tool_call_id"])
        self.assertIn("Unknown tool nope", tool["content"])
        self.assertEqual(self.steps[0].tool, "nope")

    def test_provider_failure_is_not_an_answer(self) -> None:
        for text in ("OpenAI error timeout", "LLamaCPP error refused", "503 - Unavailable - b''"):
            with self.subTest(text), self.assertRaises(AgentError):
                self._agent(FakeRouter([LLMResponse(content=text)])).answer("q")
        self.assertEqual(self._agent(FakeRouter([LLMResponse(content="404 pages are common")])).answer("q"),
                         "404 pages are common")

    def test_malformed_tool_call_is_retried(self) -> None:
        router = FakeRouter([ValueError("bad json"), LLMResponse(content="ok")])
        self.assertEqual(self._agent(router).answer("q"), "ok")

    def test_endless_tool_use_is_cut_off(self) -> None:
        router = FakeRouter([call("nope")])
        with self.assertRaises(AgentError):
            self._agent(router).answer("q")
        self.assertEqual(router.kwargs[-1]["tool_choice"], "none")
        self.assertTrue(router.kwargs[-1]["tools"])

    def test_old_results_are_dropped_to_fit_the_budget(self) -> None:
        agent = self._agent(FakeRouter([LLMResponse(content="x")]), context_chars=8000)
        messages = [{"role": "tool", "content": str(i) * 3000} for i in range(4)]
        agent._trim(messages)
        self.assertEqual([m["content"] == DROPPED for m in messages], [True, True, False, False])

    def test_subagent_reads_every_post_and_merges(self) -> None:
        router = FakeRouter([LLMResponse(content="x")])
        agent = self._agent(router, context_chars=8000)
        posts = [post(f"p{i}", f"marker{i} " + "z" * 3000) for i in range(4)] + [post("big", "y" * 9000)]
        self.assertEqual(agent._subagent("what?", posts), "note")
        reads = "".join(prompt for prompt in router.prompts if "POSTS:" in prompt)
        self.assertTrue(all(f"marker{i}" in reads for i in range(4)))
        self.assertEqual(reads.count("y" * 100), 9000 // 100)
        self.assertIn("NOTES:", router.prompts[-1])
        self.assertTrue(all(len(prompt) < 8000 for prompt in router.prompts))

    def test_exploring_subagent_cannot_start_subagents(self) -> None:
        router = FakeRouter([call("ask_subagent", question="sub?"), LLMResponse(content="found"),
                             LLMResponse(content="final")])
        self.assertEqual(self._agent(router).answer("q"), "final")
        self.assertIn("ask_subagent", router.kwargs[0]["tools"])
        self.assertNotIn("ask_subagent", router.kwargs[1]["tools"])
        self.assertIn("found", router.histories[2][-1]["content"])

    def test_failed_subagent_is_reported_to_the_main_agent(self) -> None:
        router = FakeRouter([call("ask_subagent", question="sub?"),
                             LLMResponse(content="OpenAI error too long"), LLMResponse(content="final")])
        self.assertEqual(self._agent(router).answer("q"), "final")
        self.assertIn("The subagent failed", router.histories[2][-1]["content"])


class TestAnthropicToolHistory(unittest.TestCase):
    def test_openai_tool_turns_become_content_blocks(self) -> None:
        messages = [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "1", "type": "function", "function": {"name": "t", "arguments": '{"a": 1}'}}]},
            {"role": "tool", "tool_call_id": "1", "content": "r"},
            {"role": "user", "content": "finish"},
        ]
        raw, _system = Anthropic._build_messages([], messages, None)
        self.assertEqual(Anthropic._merge_consecutive_roles(raw), [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "t", "input": {"a": 1}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "1", "content": "r"}, {"type": "text", "text": "finish"}]},
        ])


if __name__ == "__main__":
    unittest.main()
