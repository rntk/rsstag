"""Posts search: tag filter queries, cached ranking and request parsing."""

import gzip
import json
import unittest
from typing import Any, Dict, List
from unittest.mock import Mock, patch

from werkzeug.wrappers import Request, Response

from rsstag.decisions.client import DecisionsClient, DecisionsError
from rsstag.decisions.models import DecisionResponse
from rsstag.posts import RssTagPosts
from rsstag.posts_search.questions import QUESTION_NAME
from rsstag.posts_search.ranker import CACHE_COLLECTION, PostsRanker, post_state, text_limit
from rsstag.web.posts_search import (
    _categories,
    _feed_options,
    _parse_filter,
    _parse_rank,
    on_posts_search_filter_post,
)
from tests.db_utils import DBHelper


class FakeClient(DecisionsClient):
    """Posts mentioning 'apple' match; posts mentioning 'boom' fail."""

    def __init__(self) -> None:
        super().__init__("http://fake", "fake-model")
        self.calls: List[Dict[str, Any]] = []

    def call(self, state: Any, questions: Any, **_kwargs: Any) -> DecisionResponse:
        self.calls.append(state)
        text: str = state["post"]["text"]
        if "boom" in text:
            raise DecisionsError("down")
        noul: float = 0.9 if "apple" in text else 0.1
        return DecisionResponse.model_validate({
            "model": self.model,
            "answers": {QUESTION_NAME: {"type": "noul", "noul": noul}},
            "usage": {"input_tokens": 1, "output_tokens": 1},
        })


def _post(pid: str, text: str, tags: List[str], read: bool = False, date: int = 0,
          category: str = "c1", feed: str = "f") -> Dict[str, Any]:
    return {
        "owner": "u", "pid": pid, "feed_id": feed, "read": read, "tags": tags, "unix_date": date,
        "category_id": category,
        "content": {"title": f"<b>{pid}</b>", "content": gzip.compress(f"<p>{text}</p>".encode())},
    }


class TestPostsSearchDb(unittest.TestCase):
    def setUp(self) -> None:
        self.helper: DBHelper = DBHelper(port=8765)
        self.db = self.helper.create_test_db()
        self.helper.init_db_from_dict(self.db, {"posts": [
            _post("p1", "apple news", ["apple", "news"], date=3),
            _post("p2", "pear news", ["pear", "news"], read=True, date=2),
            _post("p3", "boom", ["apple"], date=1, category="c2", feed="f2"),
        ]})

    def tearDown(self) -> None:
        self.helper.drop_test_db(self.db)
        self.helper.close()

    def _pids(self, tags: List[str], match_all: bool, read: Any = None,
              categories: Any = None, feeds: Any = None) -> List[str]:
        posts = RssTagPosts(self.db).find_by_tags_filter(
            "u", tags, match_all, read, categories=categories, feeds=feeds)
        return [p["pid"] for p in posts]

    def test_categories_filter(self) -> None:
        self.assertEqual(self._pids([], True, categories=["c2"]), ["p3"])
        self.assertEqual(self._pids(["apple"], True, categories=["c1"]), ["p1"])
        self.assertEqual(self._pids([], True, categories=["c1", "c2"]), ["p1", "p2", "p3"])
        self.assertEqual(
            RssTagPosts(self.db).count_by_tags_filter("u", [], True, False, ["c1"]), 1)

    def test_feeds_filter(self) -> None:
        self.assertEqual(self._pids([], True, feeds=["f2"]), ["p3"])
        self.assertEqual(self._pids(["news"], True, feeds=["f"]), ["p1", "p2"])
        self.assertEqual(self._pids([], True, feeds=["missing"]), [])
        self.assertEqual(
            RssTagPosts(self.db).count_by_tags_filter("u", [], True, None, None, ["f2"]), 1)

    def test_categories_and_feeds_are_a_union(self) -> None:
        self.assertEqual(self._pids([], True, categories=["c2"], feeds=["f"]), ["p1", "p2", "p3"])
        self.assertEqual(self._pids(["apple"], True, read=False, categories=["c1"], feeds=["f2"]),
                         ["p1", "p3"])

    def test_tags_filter_and_or_read(self) -> None:
        self.assertEqual(self._pids(["apple", "news"], True), ["p1"])
        self.assertEqual(self._pids(["apple", "pear"], False), ["p1", "p2", "p3"])
        self.assertEqual(self._pids(["news"], False, read=False), ["p1"])
        self.assertEqual(self._pids([], True, read=True), ["p2"])
        self.assertEqual(RssTagPosts(self.db).count_by_tags_filter("u", ["apple"], True), 2)

    def test_rank_caches_scores_and_reports_failures(self) -> None:
        client = FakeClient()
        ranker = PostsRanker(self.db, client, "u", workers=2)
        posts = list(self.db.posts.find({}))
        pairs = [(p, "Feed") for p in posts]
        scores, failed = ranker.rank("apples", pairs)
        self.assertEqual(scores, {"p1": 90.0, "p2": 10.0})
        self.assertEqual(failed, ["p3"])
        self.assertEqual(len(client.calls), 3)
        scores_again, failed_again = ranker.rank("apples", pairs)
        self.assertEqual(scores_again, scores)
        self.assertEqual(failed_again, ["p3"])
        self.assertEqual(len(client.calls), 4)  # only the failed post is retried
        self.assertEqual(self.db[CACHE_COLLECTION].count_documents({"owner": "u"}), 2)
        ranker.rank("pears", pairs[:1])
        self.assertEqual(len(client.calls), 5)  # a new query is a new question


class TestPostsSearchHelpers(unittest.TestCase):
    def test_filter_returns_selected_tags_and_their_surface_forms(self) -> None:
        app: Mock = Mock()
        app.tags.get_by_tags.return_value = [{"words": ["apples", " apple ", ""]}]
        request: Request = Request.from_values(method="POST", json={"tags": ["apple", "pear"]})
        with patch("rsstag.web.posts_search._find_posts", return_value=(0, [])):
            response: Response = on_posts_search_filter_post(app, {"sid": "u"}, request)

        self.assertEqual(response.status_code, 200)
        data: dict[str, Any] = json.loads(response.get_data())["data"]
        self.assertEqual(data["highlight_words"], ["apple", "pear", "apples"])
        app.tags.get_by_tags.assert_called_once_with(
            "u", ["apple", "pear"], projection={"_id": False, "words": True}
        )

    def test_post_state_strips_html_and_truncates(self) -> None:
        state = post_state(_post("p1", "hello <i>world</i>", []), "Feed", 8)
        self.assertEqual(state, {"post": {"title": "p1", "feed": "Feed", "text": "hello wo"}})

    def test_text_limit_follows_context_budget(self) -> None:
        self.assertEqual(text_limit(0), 6000)
        self.assertEqual(text_limit(100), 500)
        self.assertEqual(text_limit(1300), 3000)

    def test_parse_filter(self) -> None:
        self.assertEqual(_parse_filter({"tags": [" a ", "a", "b"], "mode": "or", "read": "all"}),
                         (["a", "b"], False, None, [], []))
        self.assertEqual(_parse_filter({}), ([], True, False, [], []))
        self.assertEqual(_parse_filter({"categories": ["c1", " c1 ", ""]}).categories, ["c1"])
        self.assertEqual(_parse_filter({"feeds": ["f1", " f1 ", "f2"]}).feeds, ["f1", "f2"])
        for bad in ({"mode": "xor"}, {"read": "x"}, {"tags": "a"}, {"categories": "c1"},
                    {"categories": [f"c{i}" for i in range(51)]}, {"feeds": "f1"},
                    {"feeds": [f"f{i}" for i in range(101)]}):
            with self.assertRaises(ValueError):
                _parse_filter(bad)

    def test_sources_from_feeds(self) -> None:
        feeds: List[Dict[str, Any]] = [
            {"feed_id": "f2", "title": "Zeta", "category_id": "c1", "category_title": "News"},
            {"feed_id": "f1", "title": "alpha", "category_id": "c1", "category_title": "News"},
            {"feed_id": "f3", "title": "", "category_id": "c0", "category_title": "Blogs"},
            {"feed_id": "", "title": "broken"},
        ]
        self.assertEqual(_categories(feeds), [{"id": "c0", "title": "Blogs"},
                                              {"id": "c1", "title": "News"}])
        self.assertEqual([f["id"] for f in _feed_options(feeds)], ["f3", "f1", "f2"])
        self.assertEqual(_feed_options(feeds)[0]["title"], "f3")

    def test_parse_rank(self) -> None:
        self.assertEqual(_parse_rank({"query": " a  b ", "pids": ["1", 2]}), ("a b", ["1", "2"]))
        for bad in ({"query": "", "pids": ["1"]}, {"query": "a", "pids": []},
                    {"query": "a", "pids": ["1"] * 51}):
            with self.assertRaises(ValueError):
                _parse_rank(bad)


if __name__ == "__main__":
    unittest.main()
