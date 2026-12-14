"""Tests for the topic tags endpoint (/api/topic-tags).

The endpoint backs the "Tags" item of the per-topic context menu on the canvas
(/canvas) and hierarchy (/hierarchy) pages.
"""

import json
import unittest
from typing import Any

from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from rsstag.web.posts import (
    _collect_topic_tag_counts,
    _normalize_topic_path,
    _topic_scope_numbers,
    on_topic_tags_post,
)
from rsstag.web.routes import RSSTagRoutes
from tests.web_test_utils import MongoWebTestCase


class TestTopicPathHelpers(unittest.TestCase):
    """Pure helpers, no storage involved."""

    def test_normalize_topic_path_unifies_separators(self) -> None:
        self.assertEqual(_normalize_topic_path("A>B>C"), "A > B > C")
        self.assertEqual(_normalize_topic_path("A > B > C"), "A > B > C")
        self.assertEqual(_normalize_topic_path("  A >  B "), "A > B")

    def test_normalize_topic_path_drops_empty_parts(self) -> None:
        self.assertEqual(_normalize_topic_path(">A>>B>"), "A > B")
        self.assertEqual(_normalize_topic_path(""), "")
        self.assertEqual(_normalize_topic_path(None), "")

    def test_topic_scope_numbers_includes_nested_topics(self) -> None:
        groups: dict[str, Any] = {
            "Business > Finance": [1, 2],
            "Business > Finance > Banks": [3],
            "Business > Advertising": [4],
            "Business": [5],
        }
        self.assertEqual(
            _topic_scope_numbers(groups, "Business > Finance"), {1, 2, 3}
        )
        self.assertEqual(_topic_scope_numbers(groups, "Business"), {1, 2, 3, 4, 5})

    def test_topic_scope_numbers_ignores_sibling_prefixes(self) -> None:
        groups: dict[str, Any] = {
            "Sport": [1],
            "Sportswear": [2],
            "Sport > Football": [3],
        }
        self.assertEqual(_topic_scope_numbers(groups, "Sport"), {1, 3})

    def test_topic_scope_numbers_accepts_both_separators(self) -> None:
        self.assertEqual(
            _topic_scope_numbers({"Business>Finance": [7]}, "Business > Finance"), {7}
        )

    def test_topic_scope_numbers_skips_malformed_entries(self) -> None:
        groups: dict[str, Any] = {"Sport": [1, "two", None], "Music": "nope"}
        self.assertEqual(_topic_scope_numbers(groups, "Sport"), {1})


class StubPostGrouping:
    def __init__(self, docs: dict[str, dict[str, Any]]) -> None:
        self._docs: dict[str, dict[str, Any]] = docs

    def get_grouped_posts(self, owner: str, post_ids: list[Any]) -> Any:
        if len(post_ids) != 1:
            return None
        return self._docs.get(str(post_ids[0]))


class StubPosts:
    def __init__(self, posts: dict[str, list[str]]) -> None:
        self._posts: dict[str, list[str]] = posts

    def get_by_pids(self, owner: str, pids: list[str], projection: Any = None) -> Any:
        return [
            {"pid": pid, "tags": self._posts[pid]} for pid in pids if pid in self._posts
        ]


class StubTags:
    def __init__(self, words: dict[str, list[str]]) -> None:
        self._words: dict[str, list[str]] = words

    def get_by_tags(self, owner: str, tags: list[str], projection: Any = None) -> Any:
        return [
            {"tag": tag, "words": self._words[tag]} for tag in tags if tag in self._words
        ]


class StubApp:
    def __init__(
        self,
        groupings: dict[str, dict[str, Any]],
        posts: dict[str, list[str]],
        tag_words: dict[str, list[str]],
    ) -> None:
        self.post_grouping: StubPostGrouping = StubPostGrouping(groupings)
        self.posts: StubPosts = StubPosts(posts)
        self.tags: StubTags = StubTags(tag_words)
        # The real route map needs no database, and the handler builds tag
        # links through it.
        self.routes: RSSTagRoutes = RSSTagRoutes("localhost")


class TestCollectTopicTagCounts(unittest.TestCase):
    """Tag counting itself, with storage stubbed out (no MongoDB needed)."""

    def setUp(self) -> None:
        self.app: Any = StubApp(
            groupings={
                "post-1": {
                    "sentences": [
                        {"number": 1, "text": "The banks raised rates.", "read": False},
                        {"number": 2, "text": "Another bank followed.", "read": True},
                        {"number": 3, "text": "Football is unrelated.", "read": False},
                    ],
                    "groups": {
                        "Business > Finance": [1, 2],
                        "Sport > Football": [3],
                    },
                },
                "post-2": {
                    "sentences": [
                        {"number": 1, "text": "A bank opened a branch.", "read": True}
                    ],
                    "groups": {"Business > Finance > Banks": [1]},
                },
            },
            posts={
                "post-1": ["bank", "football", "rate"],
                "post-2": ["bank"],
            },
            tag_words={
                "bank": ["bank", "banks"],
                "football": ["football"],
                "rate": ["rate", "rates"],
            },
        )

    def test_every_sentence_counts_when_only_unread_is_off(self) -> None:
        counters, sentences_count = _collect_topic_tag_counts(
            self.app, "sid", ["post-1", "post-2"], "Business > Finance", False
        )
        self.assertEqual(sentences_count, 3)
        self.assertEqual(counters["bank"]["count"], 3)
        self.assertEqual(counters["bank"]["posts"], {"post-1", "post-2"})

    def test_read_sentences_drop_out_when_only_unread_is_on(self) -> None:
        counters, sentences_count = _collect_topic_tag_counts(
            self.app, "sid", ["post-1", "post-2"], "Business > Finance", True
        )
        self.assertEqual(sentences_count, 1)
        self.assertEqual(counters["bank"]["count"], 1)
        self.assertEqual(counters["bank"]["posts"], {"post-1"})

    def test_surface_forms_of_the_lemma_are_matched(self) -> None:
        counters, _ = _collect_topic_tag_counts(
            self.app, "sid", ["post-1"], "Business > Finance", False
        )
        # "rates" is a surface form of the "rate" lemma.
        self.assertEqual(counters["rate"]["count"], 1)

    def test_sibling_topics_do_not_leak_in(self) -> None:
        counters, sentences_count = _collect_topic_tag_counts(
            self.app, "sid", ["post-1", "post-2"], "Business > Finance", False
        )
        self.assertNotIn("football", counters)
        self.assertEqual(sentences_count, 3)

    def test_tags_are_matched_on_word_boundaries(self) -> None:
        app: Any = StubApp(
            groupings={
                "p": {
                    "sentences": [{"number": 1, "text": "Ranking bands.", "read": False}],
                    "groups": {"T": [1]},
                }
            },
            posts={"p": ["rank", "band"]},
            tag_words={"rank": ["rank"], "band": ["band", "bands"]},
        )
        counters, _ = _collect_topic_tag_counts(app, "sid", ["p"], "T", False)
        # "rank" is only a substring of "Ranking" and must not match.
        self.assertNotIn("rank", counters)
        self.assertEqual(counters["band"]["count"], 1)

    def test_multi_word_surface_forms_are_matched(self) -> None:
        app: Any = StubApp(
            groupings={
                "p": {
                    "sentences": [
                        {"number": 1, "text": "The central bank met.", "read": False}
                    ],
                    "groups": {"T": [1]},
                }
            },
            posts={"p": ["centralbank"]},
            tag_words={"centralbank": ["central bank"]},
        )
        counters, _ = _collect_topic_tag_counts(app, "sid", ["p"], "T", False)
        self.assertEqual(counters["centralbank"]["count"], 1)

    def test_short_tags_are_skipped(self) -> None:
        app: Any = StubApp(
            groupings={
                "p": {
                    "sentences": [{"number": 1, "text": "EU and banks.", "read": False}],
                    "groups": {"T": [1]},
                }
            },
            posts={"p": ["eu", "bank"]},
            tag_words={"eu": ["eu"], "bank": ["banks"]},
        )
        counters, _ = _collect_topic_tag_counts(app, "sid", ["p"], "T", False)
        self.assertNotIn("eu", counters)
        self.assertIn("bank", counters)

    def test_a_post_without_grouping_is_skipped(self) -> None:
        counters, sentences_count = _collect_topic_tag_counts(
            self.app, "sid", ["missing"], "Business > Finance", False
        )
        self.assertEqual(counters, {})
        self.assertEqual(sentences_count, 0)

    def test_a_tag_without_a_tag_document_falls_back_to_the_lemma(self) -> None:
        app: Any = StubApp(
            groupings={
                "p": {
                    "sentences": [{"number": 1, "text": "About crypto.", "read": False}],
                    "groups": {"T": [1]},
                }
            },
            posts={"p": ["crypto"]},
            tag_words={},
        )
        counters, _ = _collect_topic_tag_counts(app, "sid", ["p"], "T", False)
        self.assertEqual(counters["crypto"]["count"], 1)


class TestTopicTagsHandler(unittest.TestCase):
    """The request/response contract of the handler, with storage stubbed."""

    def setUp(self) -> None:
        self.app: Any = StubApp(
            groupings={
                "post-1": {
                    "sentences": [
                        {"number": 1, "text": "The banks raised rates.", "read": False},
                        {"number": 2, "text": "Another bank followed.", "read": True},
                        {"number": 3, "text": "Football is unrelated.", "read": False},
                    ],
                    "groups": {
                        "Business > Finance": [1, 2],
                        "Sport > Football": [3],
                    },
                },
                "post-2": {
                    "sentences": [
                        {"number": 1, "text": "A bank opened a branch.", "read": True}
                    ],
                    "groups": {"Business > Finance > Banks": [1]},
                },
            },
            posts={"post-1": ["bank", "football", "rate"], "post-2": ["bank"]},
            tag_words={
                "bank": ["bank", "banks"],
                "football": ["football"],
                "rate": ["rate", "rates"],
            },
        )
        self.user: dict[str, Any] = {
            "sid": "topic-tags-sid",
            "settings": {"only_unread": False},
        }

    @staticmethod
    def _request(body: str) -> Request:
        return Request(
            EnvironBuilder(
                method="POST", data=body, content_type="application/json"
            ).get_environ()
        )

    def _call(self, **body: Any) -> tuple[int, dict[str, Any]]:
        response = on_topic_tags_post(
            self.app, self.user, self._request(json.dumps(body))
        )
        return response.status_code, json.loads(response.get_data(as_text=True))

    def test_every_sentence_is_reported_when_only_unread_is_off(self) -> None:
        status, payload = self._call(
            topic="Business > Finance", post_ids=["post-1", "post-2"]
        )
        self.assertEqual(status, 200)
        data = payload["data"]
        self.assertEqual(data["topic"], "Business > Finance")
        self.assertEqual(data["sentences_count"], 3)
        tags = {tag["tag"]: tag for tag in data["tags"]}
        self.assertEqual(tags["bank"]["count"], 3)
        # The two read matches and the unread one span both posts.
        self.assertEqual(tags["bank"]["posts_count"], 2)
        self.assertNotIn("football", tags)

    def test_the_only_unread_setting_narrows_counts_and_posts(self) -> None:
        self.user["settings"]["only_unread"] = True
        _, payload = self._call(
            topic="Business > Finance", post_ids=["post-1", "post-2"]
        )
        data = payload["data"]
        self.assertEqual(data["sentences_count"], 1)
        tags = {tag["tag"]: tag for tag in data["tags"]}
        self.assertEqual(tags["bank"]["count"], 1)
        self.assertEqual(tags["bank"]["posts_count"], 1)

    def test_a_tag_of_read_sentences_only_drops_out_for_only_unread(self) -> None:
        self.user["settings"]["only_unread"] = True
        _, payload = self._call(topic="Business > Finance > Banks", post_ids=["post-2"])
        data = payload["data"]
        self.assertEqual(data["sentences_count"], 0)
        self.assertEqual(data["tags"], [])

    def test_tags_are_sorted_by_count_then_name(self) -> None:
        _, payload = self._call(
            topic="Business > Finance", post_ids=["post-1", "post-2"]
        )
        counts = [(tag["count"], tag["tag"]) for tag in payload["data"]["tags"]]
        self.assertEqual(counts, sorted(counts, key=lambda item: (-item[0], item[1])))

    def test_tag_links_point_to_the_tag_info_page(self) -> None:
        _, payload = self._call(topic="Business > Finance", post_ids=["post-1"])
        tags = {tag["tag"]: tag for tag in payload["data"]["tags"]}
        self.assertEqual(tags["bank"]["url"], "/tag-info/bank")

    def test_topic_separator_is_normalized_in_the_response(self) -> None:
        _, payload = self._call(topic="Business>Finance", post_ids=["post-1"])
        self.assertEqual(payload["data"]["topic"], "Business > Finance")

    def test_empty_post_ids_return_an_empty_result(self) -> None:
        status, payload = self._call(topic="Business > Finance", post_ids=[])
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["tags"], [])
        self.assertEqual(payload["data"]["sentences_count"], 0)

    def test_missing_topic_is_rejected(self) -> None:
        status, payload = self._call(topic="  ", post_ids=["post-1"])
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_malformed_json_is_rejected(self) -> None:
        response = on_topic_tags_post(
            self.app, self.user, self._request("{not json")
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", json.loads(response.get_data(as_text=True)))

    def test_storage_failure_returns_500(self) -> None:
        def boom(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("storage down")

        self.app.post_grouping.get_grouped_posts = boom
        status, payload = self._call(
            topic="Business > Finance", post_ids=["post-1"]
        )
        self.assertEqual(status, 500)
        self.assertIn("error", payload)


class TestWebTopicTags(MongoWebTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = "topictagsuser"
        _, self.sid = self.seed_test_user(self.owner, "password")
        self.client = self.get_authenticated_client(self.sid)
        # Seeded users get only_unread on; most cases here check the full scope.
        self._set_only_unread(False)

        self.test_db.posts.insert_one(
            {
                "owner": self.sid,
                "pid": "post-1",
                "feed_id": "feed-1",
                "read": False,
                "processing": 0,
                "tags": ["bank", "football", "advert"],
                "content": {"title": "First post"},
            }
        )
        self.test_db.posts.insert_one(
            {
                "owner": self.sid,
                "pid": "post-2",
                "feed_id": "feed-1",
                "read": False,
                "processing": 0,
                "tags": ["bank"],
                "content": {"title": "Second post"},
            }
        )
        for tag, words in (
            ("bank", ["bank", "banks"]),
            ("football", ["football"]),
            ("advert", ["advert"]),
        ):
            self.test_db.tags.insert_one(
                {
                    "owner": self.sid,
                    "tag": tag,
                    "words": words,
                    "posts_count": 1,
                    "unread_count": 1,
                    "local_url": f"/entity/{tag}",
                    "processing": 0,
                    "temperature": 1,
                    "freq": 1.0,
                    "sentiment": [],
                }
            )

        self.app.post_grouping.save_grouped_posts(
            self.sid,
            ["post-1"],
            [
                {"number": 1, "text": "The banks raised rates.", "read": False},
                {"number": 2, "text": "Another bank followed.", "read": True},
                {"number": 3, "text": "Football is unrelated here.", "read": False},
            ],
            {"Business > Finance": [1, 2], "Sport > Football": [3]},
        )
        self.app.post_grouping.save_grouped_posts(
            self.sid,
            ["post-2"],
            [{"number": 1, "text": "A bank opened a branch.", "read": True}],
            {"Business > Finance > Banks": [1]},
        )

    def _set_only_unread(self, only_unread: bool) -> None:
        self.test_db.users.update_one(
            {"sid": self.sid}, {"$set": {"settings.only_unread": only_unread}}
        )

    def _request(
        self, topic: str, post_ids: list[str]
    ) -> tuple[int, dict[str, Any]]:
        response = self.client.post(
            "/api/topic-tags",
            data=json.dumps({"topic": topic, "post_ids": post_ids}),
            content_type="application/json",
        )
        return response.status_code, json.loads(response.get_data(as_text=True))

    def test_returns_tags_of_the_topic_scope(self) -> None:
        status, payload = self._request("Business > Finance", ["post-1", "post-2"])
        self.assertEqual(status, 200)
        tags = {tag["tag"]: tag for tag in payload["data"]["tags"]}
        self.assertIn("bank", tags)
        # "football" belongs to a sibling topic, so it must not appear here.
        self.assertNotIn("football", tags)
        self.assertEqual(tags["bank"]["count"], 3)
        self.assertEqual(tags["bank"]["posts_count"], 2)
        self.assertEqual(payload["data"]["sentences_count"], 3)

    def test_matches_surface_forms_of_the_tag_lemma(self) -> None:
        _, payload = self._request("Business > Finance", ["post-1"])
        tags = {tag["tag"]: tag for tag in payload["data"]["tags"]}
        # "banks" is a surface form of the "bank" lemma: both sentences count.
        self.assertEqual(tags["bank"]["count"], 2)

    def test_the_only_unread_setting_keeps_unread_sentences_only(self) -> None:
        self._set_only_unread(True)
        _, payload = self._request("Business > Finance", ["post-1", "post-2"])
        tags = {tag["tag"]: tag for tag in payload["data"]["tags"]}
        self.assertEqual(tags["bank"]["count"], 1)
        self.assertEqual(tags["bank"]["posts_count"], 1)
        self.assertEqual(payload["data"]["sentences_count"], 1)

    def test_nested_topics_are_included(self) -> None:
        _, payload = self._request("Business", ["post-1", "post-2"])
        self.assertEqual(payload["data"]["sentences_count"], 3)
        _, only_leaf = self._request("Business > Finance > Banks", ["post-2"])
        self.assertEqual(only_leaf["data"]["sentences_count"], 1)

    def test_tag_url_points_to_the_tag_info_page(self) -> None:
        _, payload = self._request("Business > Finance", ["post-1"])
        tags = {tag["tag"]: tag for tag in payload["data"]["tags"]}
        self.assertEqual(tags["bank"]["url"], "/tag-info/bank")

    def test_topic_path_separator_is_normalized(self) -> None:
        _, with_spaces = self._request("Business > Finance", ["post-1"])
        _, without_spaces = self._request("Business>Finance", ["post-1"])
        self.assertEqual(with_spaces["data"], without_spaces["data"])

    def test_unknown_topic_returns_empty_tags(self) -> None:
        status, payload = self._request("Nothing > Here", ["post-1"])
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["tags"], [])
        self.assertEqual(payload["data"]["sentences_count"], 0)

    def test_missing_topic_is_rejected(self) -> None:
        status, payload = self._request("", ["post-1"])
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_invalid_json_is_rejected(self) -> None:
        response = self.client.post(
            "/api/topic-tags", data="{not json", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)

    def test_requires_authentication(self) -> None:
        response = self.build_client().post(
            "/api/topic-tags",
            data=json.dumps({"topic": "Business", "post_ids": ["post-1"]}),
            content_type="application/json",
        )
        self.assertIn(response.status_code, [301, 302])


class _CloudStubPosts(StubPosts):
    def __init__(self, posts: dict[str, list[str]], total_count: int) -> None:
        super().__init__(posts)
        self._total_count: int = total_count

    def count(self, owner: str) -> int:
        return self._total_count


class _CloudStubTags:
    def __init__(self, docs: dict[str, dict[str, Any]]) -> None:
        self._docs: dict[str, dict[str, Any]] = docs

    def get_by_tags(self, owner: str, tags: list[str], projection: Any = None) -> Any:
        return [
            {"tag": tag, **self._docs[tag]} for tag in tags if tag in self._docs
        ]


class _CloudStubApp:
    def __init__(
        self,
        groupings: dict[str, dict[str, Any]],
        posts: dict[str, list[str]],
        tag_docs: dict[str, dict[str, Any]],
        total_posts: int,
    ) -> None:
        self.post_grouping: StubPostGrouping = StubPostGrouping(groupings)
        self.posts: _CloudStubPosts = _CloudStubPosts(posts, total_posts)
        self.tags: _CloudStubTags = _CloudStubTags(tag_docs)
        self.routes: RSSTagRoutes = RSSTagRoutes("localhost")


class TestTopicTagsCloudMode(unittest.TestCase):
    """TF-IDF ranking, noise filtering, and sentence scoping for mode='cloud'."""

    @staticmethod
    def _request(body: dict[str, Any]) -> Request:
        return Request(
            EnvironBuilder(
                method="POST", data=json.dumps(body), content_type="application/json"
            ).get_environ()
        )

    def _call(self, app: Any, **body: Any) -> tuple[int, dict[str, Any]]:
        user: dict[str, Any] = {"sid": "cloud-sid", "settings": {"only_unread": False}}
        response = on_topic_tags_post(app, user, self._request(body))
        return response.status_code, json.loads(response.get_data(as_text=True))

    def test_filters_stopwords_junk_hidden_noise_and_high_df_tags(self) -> None:
        app = _CloudStubApp(
            groupings={
                "p1": {
                    "sentences": [
                        {
                            "number": 1,
                            "text": "The https 1234 ab12cd hiddenword noisyword commonword rareterm topicterm.",
                            "read": False,
                        }
                    ],
                    "groups": {"Tech > AI": [1]},
                }
            },
            posts={
                "p1": [
                    "the",
                    "https",
                    "1234",
                    "ab12cd",
                    "hiddenword",
                    "noisyword",
                    "commonword",
                    "rareterm",
                    "topicterm",
                ]
            },
            tag_docs={
                "the": {"words": ["the"], "posts_count": 50},
                "https": {"words": ["https"], "posts_count": 30},
                "1234": {"words": ["1234"], "posts_count": 5},
                "ab12cd": {"words": ["ab12cd"], "posts_count": 2},
                "hiddenword": {
                    "words": ["hiddenword"],
                    "posts_count": 2,
                    "user_rank": "hidden",
                },
                "noisyword": {
                    "words": ["noisyword"],
                    "posts_count": 3,
                    "rank": {"noise": True},
                },
                "commonword": {"words": ["commonword"], "posts_count": 40},
                "rareterm": {"words": ["rareterm"], "posts_count": 2},
                "topicterm": {"words": ["topicterm"], "posts_count": 5},
            },
            total_posts=100,
        )

        status, payload = self._call(
            app, topic="Tech > AI", post_ids=["p1"], mode="cloud"
        )
        self.assertEqual(status, 200)
        names = [item["tag"] for item in payload["data"]["tags"]]
        self.assertEqual(names, ["rareterm", "topicterm"])
        self.assertGreater(
            payload["data"]["tags"][0]["tfidf"], payload["data"]["tags"][1]["tfidf"]
        )
        self.assertEqual(payload["data"]["tags"][0]["weight"], 1.0)
        self.assertEqual(payload["data"]["tags"][1]["weight"], 0.0)

    def test_tfidf_prefers_rare_and_topic_frequent_tags(self) -> None:
        app = _CloudStubApp(
            groupings={
                "p1": {
                    "sentences": [
                        {"number": 1, "text": "quantum qubit general", "read": False},
                        {"number": 2, "text": "quantum qubit general", "read": False},
                        {"number": 3, "text": "quantum general", "read": False},
                    ],
                    "groups": {"Science > Physics": [1, 2, 3]},
                }
            },
            posts={"p1": ["quantum", "qubit", "general"]},
            tag_docs={
                "quantum": {"words": ["quantum"], "posts_count": 2},
                "qubit": {"words": ["qubit"], "posts_count": 10},
                "general": {"words": ["general"], "posts_count": 20},
            },
            total_posts=100,
        )

        _, payload = self._call(
            app, topic="Science > Physics", post_ids=["p1"], mode="cloud"
        )
        tags = payload["data"]["tags"]
        self.assertEqual([item["tag"] for item in tags], ["quantum", "qubit", "general"])
        for item in tags:
            self.assertGreaterEqual(item["weight"], 0.0)
            self.assertLessEqual(item["weight"], 1.0)

    def test_sentence_numbers_scopes_to_hovered_run_and_limit_caps_results(self) -> None:
        app = _CloudStubApp(
            groupings={
                "p1": {
                    "sentences": [
                        {"number": 1, "text": "alpha beta gamma", "read": False},
                        {"number": 2, "text": "delta", "read": False},
                    ],
                    "groups": {"Tech > Systems": [1, 2]},
                }
            },
            posts={"p1": ["alpha", "beta", "gamma", "delta"]},
            tag_docs={
                "alpha": {"words": ["alpha"], "posts_count": 1},
                "beta": {"words": ["beta"], "posts_count": 2},
                "gamma": {"words": ["gamma"], "posts_count": 3},
                "delta": {"words": ["delta"], "posts_count": 1},
            },
            total_posts=50,
        )

        _, payload = self._call(
            app,
            topic="Tech > Systems",
            post_ids=["p1"],
            sentence_numbers=[1],
            mode="cloud",
            limit=2,
        )
        self.assertEqual(payload["data"]["sentences_count"], 1)
        names = [item["tag"] for item in payload["data"]["tags"]]
        self.assertNotIn("delta", names)
        self.assertEqual(len(names), 2)
        self.assertEqual(names, ["alpha", "beta"])

    def test_pinned_tag_bypasses_soft_noise_and_fallback_when_all_soft_noise(self) -> None:
        app = _CloudStubApp(
            groupings={
                "p1": {
                    "sentences": [
                        {"number": 1, "text": "pinnedtag noisyone", "read": False},
                    ],
                    "groups": {"Topic": [1]},
                }
            },
            posts={"p1": ["pinnedtag", "noisyone"]},
            tag_docs={
                "pinnedtag": {
                    "words": ["pinnedtag"],
                    "posts_count": 80,
                    "rank": {"noise": True},
                    "user_rank": "pinned",
                },
                "noisyone": {
                    "words": ["noisyone"],
                    "posts_count": 80,
                    "rank": {"noise": True},
                },
            },
            total_posts=100,
        )

        _, payload = self._call(app, topic="Topic", post_ids=["p1"], mode="cloud")
        self.assertEqual([item["tag"] for item in payload["data"]["tags"]], ["pinnedtag"])

        # When only soft-noise tags remain (not pinned, not hard noise), fallback keeps them.
        app_fallback = _CloudStubApp(
            groupings={
                "p1": {
                    "sentences": [{"number": 1, "text": "noisyone", "read": False}],
                    "groups": {"Topic": [1]},
                }
            },
            posts={"p1": ["noisyone"]},
            tag_docs={
                "noisyone": {
                    "words": ["noisyone"],
                    "posts_count": 80,
                    "rank": {"noise": True},
                }
            },
            total_posts=100,
        )
        _, fallback_payload = self._call(
            app_fallback, topic="Topic", post_ids=["p1"], mode="cloud"
        )
        self.assertEqual(
            [item["tag"] for item in fallback_payload["data"]["tags"]], ["noisyone"]
        )


if __name__ == "__main__":
    unittest.main()
