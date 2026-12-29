"""DB-backed tests: feed review page, API, queue integration and the post tools."""

import gzip
import json
from typing import Any, Dict, List
from unittest.mock import MagicMock

from rsstag.feed_review.runner import FeedReviewRunner
from rsstag.feed_review.sources import FeedCatalog
from rsstag.feed_review.tools import PostTools, ToolInputError
from rsstag.feed_reviews import RssTagFeedReviews
from rsstag.llm.base import LLMResponse, ToolCall
from rsstag.tasks import TASK_FEED_REVIEW, TASK_NOOP
from tests.test_feed_review import STORIES
from tests.web_test_utils import MongoWebTestCase


class TestWebFeedReview(MongoWebTestCase):
    counter: int = 0

    def setUp(self) -> None:
        super().setUp()
        for name in ("feeds", "posts", "feed_reviews", "tasks"):
            self.test_db[name].delete_many({})
        type(self).counter += 1
        self.user, self.sid = self.seed_test_user(f"review{self.counter}", "pass")
        self.client = self.get_authenticated_client(self.sid)
        for feed, category in (("a", "c1"), ("b", "c1"), ("x", "c2")):
            self._feed(self.sid, feed, category)
        for i in range(6):
            self._post(self.sid, i, "a", STORIES[i], i)
            self._post(self.sid, f"b{i}", "b", STORIES[i], i)
            self._post(self.sid, f"x{i}", "x", STORIES[7 - i % 2] + f" unique{i}", i)
        self._feed("stranger", "s", "c1")
        self._post("stranger", "secret", "s", STORIES[0], 0)
        self.store = RssTagFeedReviews(self.test_db)

    def _feed(self, owner: str, feed_id: str, category: str) -> None:
        self.test_db.feeds.insert_one({
            "owner": owner, "feed_id": feed_id, "title": f"Feed </script>{feed_id}",
            "category_id": category, "category_title": category.upper()})

    def _post(self, owner: str, pid: Any, feed_id: str, text: str, day: int) -> None:
        self.test_db.posts.insert_one({
            "owner": owner, "pid": pid, "feed_id": feed_id, "read": False,
            "unix_date": 1_700_000_000 + day * 86400,
            "content": {"title": text[:20], "content": gzip.compress(f"<p>{text}</p>".encode())}})

    def _create(self, kind: str, params: Dict[str, Any]) -> Dict[str, Any]:
        response = self.client.post("/api/feed-reviews", json={"kind": kind, "params": params})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()["data"]

    def _work(self, router: Any = None) -> None:
        task = self.app.tasks.get_task(self.app.users)
        self.assertEqual(task["type"], TASK_FEED_REVIEW)
        FeedReviewRunner(self.test_db, router or MagicMock(), self.app.config, self.sid, {}).run(task["data"])
        self.app.tasks.finish_task(task)

    def _sources(self, *feeds: str) -> List[Dict[str, str]]:
        return [{"kind": "feed", "id": feed} for feed in feeds]

    def test_compare_through_the_queue(self) -> None:
        review = self._create("compare", {"sources": self._sources("a", "b", "x")})
        self.assertEqual(review["status"], "pending")
        self._work()
        done = self.client.get(f"/api/feed-reviews/{review['id']}").get_json()["data"]
        self.assertEqual(done["status"], "done", done["error"])
        overlap = {(p["a"], p["b"]): p["similarity"] for p in done["result"]["pairs"]}
        self.assertEqual(overlap[("feed:a", "feed:b")], 100.0)
        self.assertEqual(overlap[("feed:a", "feed:x")], 0.0)
        self.assertEqual(self.test_db.tasks.count_documents({"type": TASK_FEED_REVIEW}), 0)

    def test_ask_runs_tools_and_stores_steps(self) -> None:
        router = MagicMock()
        router.get_handler.return_value = None
        router.call_with_tools.side_effect = [
            LLMResponse(tool_calls=(ToolCall("list_sources", {}, "1"), ToolCall("read_post", {"post_id": "0"}, "2"))),
            LLMResponse(content="Answer [post:0]"),
        ]
        review = self._create("ask", {"query": "what?", "sources": self._sources("a")})
        self._work(router)
        done = self.client.get(f"/api/feed-reviews/{review['id']}").get_json()["data"]
        self.assertEqual(done["result"]["answer"], "Answer [post:0]", done["error"])
        self.assertEqual([step["tool"] for step in done["steps"]], ["list_sources", "read_post"])
        self.assertIn(STORIES[0], done["steps"][1]["result"])
        self.assertNotIn("Feed </script>b", done["steps"][0]["result"])

    def test_failure_is_shown_and_can_be_retried(self) -> None:
        review = self._create("rank", {"query": "q", "sources": self._sources("a"), "method": "llm"})
        self.test_db.feeds.delete_one({"owner": self.sid, "feed_id": "a"})
        self._work()
        url: str = f"/api/feed-reviews/{review['id']}"
        failed = self.client.get(url).get_json()["data"]
        self.assertEqual(failed["status"], "failed")
        self.assertIn("no longer exist", failed["error"])
        self.assertEqual(self.client.post(url + "/retry", json={}).get_json()["data"]["status"], "pending")

    def test_deleted_run_stops_and_is_not_revived(self) -> None:
        review = self._create("compare", {"sources": self._sources("a", "b")})
        claimed = self.store.claim_next(self.sid)
        self.assertEqual(self.client.post(f"/api/feed-reviews/{review['id']}/retry").status_code, 409)
        self.assertEqual(self.client.delete(f"/api/feed-reviews/{review['id']}").status_code, 200)
        FeedReviewRunner(self.test_db, MagicMock(), self.app.config, self.sid, {}).run(claimed)
        self.assertIsNone(self.store.get_by_id(self.sid, review["id"]))

    def test_empty_queue_completes(self) -> None:
        review = self._create("compare", {"sources": self._sources("a", "b")})
        self.store.delete(self.sid, review["id"])
        self.assertEqual(self.app.tasks.get_task(self.app.users)["type"], TASK_NOOP)
        self.assertEqual(self.test_db.tasks.count_documents({}), 0)

    def test_bad_requests(self) -> None:
        self.assertEqual(self.client.post("/api/feed-reviews", json={"kind": "compare"}).status_code, 400)
        self.assertEqual(self.client.post("/api/feed-reviews", data="{").status_code, 400)
        self.assertEqual(self.client.get("/api/feed-reviews/zzz").status_code, 404)
        self.assertEqual(self.client.get("/compare-feeds/zzz").status_code, 404)

    def test_reviews_are_private(self) -> None:
        review = self._create("compare", {"sources": self._sources("a", "b")})
        _user, other = self.seed_test_user(f"other{self.counter}", "pass")
        client = self.get_authenticated_client(other)
        self.assertEqual(client.get(f"/api/feed-reviews/{review['id']}").status_code, 404)
        self.assertEqual(client.delete(f"/api/feed-reviews/{review['id']}").status_code, 404)

    def test_page_embeds_data_safely(self) -> None:
        page: str = self.client.get("/compare-feeds/?category=c1&feed=x").get_data(as_text=True)
        raw: str = page.split('type="application/json">')[1].split("</script>")[0]
        data: Dict[str, Any] = json.loads(raw)
        self.assertEqual([category["id"] for category in data["categories"]], ["c1", "c2"])
        self.assertEqual(data["selected"], [{"kind": "category", "id": "c1"}, {"kind": "feed", "id": "x"}])

    def test_category_limited_to_one_provider(self) -> None:
        self.test_db.feeds.update_one({"owner": self.sid, "feed_id": "a"}, {"$set": {"provider": "telegram"}})
        catalog = FeedCatalog(self.test_db, self.sid)
        scoped, rest, whole = catalog.resolve([
            {"kind": "category", "id": "c1", "provider": "telegram"},
            {"kind": "category", "id": "c1", "provider": "other"}, {"kind": "category", "id": "c1"}])
        self.assertEqual((scoped.feed_ids, rest.feed_ids, whole.feed_ids), (["a"], ["b"], ["a", "b"]))
        self.assertEqual((scoped.key, scoped.title), ("category:c1@telegram", "C1 (telegram)"))

    # --- tools --------------------------------------------------------------------

    def _tools(self, *scope: str) -> PostTools:
        return PostTools(self.test_db, self.sid, FeedCatalog(self.test_db, self.sid), set(scope), MagicMock())

    def test_tools_stay_in_scope(self) -> None:
        tools = self._tools("a")
        for args in ({"post_id": "b0"}, {"post_id": "secret"}):
            with self.subTest(args), self.assertRaises(ToolInputError):
                tools.read_post(args)
        with self.assertRaises(ToolInputError):
            tools.list_posts({"feed_ids": ["b"]})
        self.assertEqual(tools.list_posts({"category_ids": ["c1"]})["total"], 6)
        self.assertEqual({row["feed_id"] for row in tools.list_sources({})["feeds"]}, {"a"})

    def test_list_search_and_compare_tools(self) -> None:
        tools = self._tools("a", "b", "x")
        page = tools.list_posts({"feed_ids": "a", "limit": 2, "offset": 1})
        self.assertEqual([row["post_id"] for row in page["posts"]], ["4", "3"])
        found = tools.search_posts({"words": "VOLCANO airport"})
        self.assertEqual({row["post_id"] for row in found["posts"]}, {"5", "b5"})
        pairs = tools.compare_sources({"feed_ids": ["a", "b"]})["pairs"]
        self.assertEqual(pairs[0]["percent_of_a_in_b"], 100.0)
