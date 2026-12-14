"""Posts search canvas: canvas data for result pids and batch topic generation."""

import json
import unittest
from typing import Any, Dict, List
from unittest.mock import Mock

from werkzeug.wrappers import Request, Response

from rsstag.feeds import RssTagFeeds
from rsstag.post_grouping import RssTagPostGrouping
from rsstag.posts import RssTagPosts
from rsstag.tasks import TASK_POST_GROUPING, RssTagTasks
from rsstag.web.posts_search_canvas import (
    MAX_CANVAS_PIDS,
    _parse_pids,
    on_posts_search_canvas_posts_post,
    on_posts_search_topics_post,
    topics_status,
)
from tests.db_utils import DBHelper

USER: Dict[str, Any] = {"sid": "u", "provider": "", "settings": {}}


def _post(pid: str, **extra: Any) -> Dict[str, Any]:
    post: Dict[str, Any] = {
        "owner": "u", "pid": pid, "feed_id": "f", "read": False, "url": f"http://x/{pid}",
        "content": {"title": f"Title {pid}", "content": b""},
    }
    post.update(extra)
    return post


def _json_request(body: Dict[str, Any]) -> Request:
    return Request.from_values(method="POST", json=body)


def _data(response: Response) -> Dict[str, Any]:
    return json.loads(response.get_data())["data"]


class TestPostsSearchCanvasDb(unittest.TestCase):
    def setUp(self) -> None:
        self.helper: DBHelper = DBHelper(port=8765)
        self.db = self.helper.create_test_db()
        grouping: RssTagPostGrouping = RssTagPostGrouping(self.db)
        self.helper.init_db_from_dict(self.db, {
            "posts": [_post("p1", grouping=1), _post("p2"), _post("p3", grouping=1), _post("p4")],
            "feeds": [{"owner": "u", "feed_id": "f", "title": "Feed", "local_url": "/feed/f"}],
            "post_grouping": [{
                "owner": "u",
                "post_ids": ["p1"],
                "post_ids_hash": grouping._generate_post_ids_hash(["p1"]),
                "sentences": [{"number": 1, "text": "Hello."}],
                "groups": {"Greeting > Hello": [1]},
            }],
        })
        self.app: Mock = Mock()
        self.app.posts = RssTagPosts(self.db)
        self.app.feeds = RssTagFeeds(self.db)
        self.app.tasks = RssTagTasks(self.db)
        self.app.post_grouping = grouping
        self.app.config = {"settings": {"host_name": "localhost"}}

    def tearDown(self) -> None:
        self.helper.drop_test_db(self.db)
        self.helper.close()

    def _canvas(self, pids: List[str]) -> List[Dict[str, Any]]:
        response: Response = on_posts_search_canvas_posts_post(
            self.app, USER, _json_request({"pids": pids}))
        self.assertEqual(response.status_code, 200)
        return _data(response)["posts"]

    def test_canvas_posts_keep_order_and_report_topics_status(self) -> None:
        posts = self._canvas(["p3", "p1", "p2", "missing"])
        self.assertEqual([p["post_id"] for p in posts], ["p3", "p1", "p2"])
        self.assertEqual([p["topics_status"] for p in posts], ["failed", "ready", "missing"])
        self.assertEqual(posts[1]["groups"], {"Greeting > Hello": [1]})
        self.assertEqual(posts[1]["sentences"], [{"number": 1, "text": "Hello."}])
        self.assertEqual(posts[1]["feed_title"], "Feed")

    def test_topics_queues_one_task_for_unprocessed_posts_only(self) -> None:
        response: Response = on_posts_search_topics_post(
            self.app, USER, _json_request({"pids": ["p1", "p2", "p3", "p4"]}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(_data(response)["queued"], ["p2", "p4"])
        tasks = list(self.db.tasks.find({"user": "u", "type": TASK_POST_GROUPING}))
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["scope"]["post_ids"], ["p2", "p4"])
        statuses = [p["topics_status"] for p in self._canvas(["p2", "p4"])]
        self.assertEqual(statuses, ["pending", "pending"])

        again: Response = on_posts_search_topics_post(
            self.app, USER, _json_request({"pids": ["p2", "p4"]}))
        self.assertEqual(_data(again)["queued"], [])

    def test_pending_ignores_stopped_tasks_and_grouped_posts(self) -> None:
        self.db.tasks.insert_one({
            "user": "u", "type": TASK_POST_GROUPING, "failed": True,
            "scope": {"mode": "posts", "post_ids": ["p2"]},
        })
        self.db.tasks.insert_one({
            "user": "u", "type": TASK_POST_GROUPING,
            "scope": {"mode": "posts", "post_ids": ["p1", "p4"]},
        })
        pending = self.app.tasks.get_pending_grouping_post_ids("u", ["p1", "p2", "p4"])
        self.assertEqual(pending, {"p4"})


class TestPostsSearchCanvasHelpers(unittest.TestCase):
    def test_parse_pids(self) -> None:
        self.assertEqual(_parse_pids({"pids": ["1", 1, "2", ""]}), ["1", "2"])
        self.assertEqual(_parse_pids({"pids": []}), [])
        for bad in ({}, {"pids": "1"}, {"pids": [None]}, {"pids": ["1"] * (MAX_CANVAS_PIDS + 1)}):
            with self.assertRaises(ValueError):
                _parse_pids(bad)

    def test_topics_status(self) -> None:
        ready: Dict[str, Any] = {"groups": {"a": [1]}, "sentences": [{"number": 1}]}
        self.assertEqual(topics_status({"pid": "1"}, ready, set()), "ready")
        self.assertEqual(topics_status({"pid": "1", "grouping": 1}, {}, set()), "failed")
        self.assertEqual(topics_status({"pid": "1"}, {}, {"1"}), "pending")
        self.assertEqual(topics_status({"pid": "1"}, {}, set()), "missing")

    def test_bad_request_is_rejected(self) -> None:
        response: Response = on_posts_search_topics_post(
            Mock(), USER, _json_request({"pids": "p1"}))
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
