import logging
import time
import uuid
import gzip
from typing import Optional, List, Dict, Any, Set, Tuple, Callable, Literal, Iterator
from rsstag.users import RssTagUsers
from pymongo import MongoClient, UpdateOne, ReturnDocument
from bson.objectid import ObjectId
from rsstag.llm.batch import BatchTaskStatus
from rsstag.post_grouping import RssTagPostGrouping
import rsstag.providers.providers as data_providers
from rsstag.quality import build_scope_key
from rsstag.feed_reviews import RssTagFeedReviews
from rsstag.summary_trees import RssTagSummaryTrees
from rsstag.tags import RssTagTags
from rsstag.tag_rank import pending_base_rank_query
from rsstag.topic_merge import build_pending_topic_merge_query
from rsstag.task_state import (
    TaskStateMachine,
    TASK_STATUS_PENDING,
    TASK_STATUS_RUNNING,
    TASK_STATUS_DEAD,
    TASK_STATUS_PAUSED,
    DEFAULT_LEASE_SECONDS,
)

TASK_ALL = -1
TASK_NOOP = 0
TASK_DOWNLOAD = 1
TASK_MARK = 2
TASK_TAGS = 3
TASK_WORDS = 4
TASK_LETTERS = 5
TASK_NER = 6
TASK_CLUSTERING = 7
TASK_W2V = 8
TASK_D2V = 9
TASK_TAGS_SENTIMENT = 10
TASK_TAGS_GROUP = 11
TASK_TAGS_RANK = 14
TASK_FASTTEXT = 15
TASK_MARK_TELEGRAM = 17
TASK_GMAIL_SORT = 18
TASK_POST_GROUPING = 19
TASK_TAG_CLASSIFICATION = 20
TASK_POST_GROUPING_BATCH = 21
TASK_TAG_CLASSIFICATION_BATCH = 22
TASK_DELETE_FEEDS = 23
TASK_POST_GROUPING_CLEANUP = 24
TASK_SNIPPET_CLUSTERING = 25
TASK_ANTHOLOGY = 26
TASK_TOPIC_MERGE = 27
TASK_RAW_DOWNLOAD = 28
TASK_RAW_TO_POSTS = 29
TASK_TAGS_TOPICS = 30
TASK_POST_QUALITY = 31
TASK_SOURCE_QUALITY = 32
TASK_FEEDS_LIST = 33
# Whole-user tag ranking passes that add keys to each tag's ``rank`` subdoc.
TASK_TAGS_CORPUS_RANK = 34
TASK_TAGS_COOC_RANK = 35
TASK_TAGS_EMBED_RANK = 36
TASK_TAGS_LLM_RANK = 37
TASK_SUMMARY_TREE = 38
TASK_FEED_REVIEW = 39

SCOPE_MODE_ALL = "all"
SCOPE_MODE_POSTS = "posts"
SCOPE_MODE_FEEDS = "feeds"
SCOPE_MODE_CATEGORIES = "categories"
SCOPE_MODE_PROVIDER = "provider"
SUPPORTED_SCOPE_MODES = {
    SCOPE_MODE_ALL,
    SCOPE_MODE_POSTS,
    SCOPE_MODE_FEEDS,
    SCOPE_MODE_CATEGORIES,
    SCOPE_MODE_PROVIDER,
}

SCOPE_REQUIREMENTS: Dict[str, Tuple[str, str]] = {
    SCOPE_MODE_POSTS: ("post_ids", "Scope mode 'posts' requires at least one post id."),
    SCOPE_MODE_FEEDS: ("feed_ids", "Scope mode 'feeds' requires at least one feed id."),
    SCOPE_MODE_CATEGORIES: (
        "category_ids",
        "Scope mode 'categories' requires at least one category id.",
    ),
    SCOPE_MODE_PROVIDER: (
        "provider",
        "Scope mode 'provider' requires a provider value.",
    ),
}

SCOPE_CAPABILITY_GLOBAL_ONLY = "global_only"
SCOPE_CAPABILITY_SCOPED_SUPPORTED = "scoped_supported"

TASK_SCOPE_REGISTRY: Dict[int, Dict[str, Any]] = {
    TASK_W2V: {"scope": SCOPE_CAPABILITY_GLOBAL_ONLY},
    TASK_FASTTEXT: {"scope": SCOPE_CAPABILITY_GLOBAL_ONLY},
    TASK_POST_GROUPING: {"scope": SCOPE_CAPABILITY_SCOPED_SUPPORTED},
    TASK_POST_GROUPING_BATCH: {"scope": SCOPE_CAPABILITY_SCOPED_SUPPORTED},
    TASK_POST_GROUPING_CLEANUP: {"scope": SCOPE_CAPABILITY_SCOPED_SUPPORTED},
    TASK_ANTHOLOGY: {"scope": SCOPE_CAPABILITY_SCOPED_SUPPORTED},
    TASK_TOPIC_MERGE: {"scope": SCOPE_CAPABILITY_SCOPED_SUPPORTED},
    TASK_POST_QUALITY: {"scope": SCOPE_CAPABILITY_SCOPED_SUPPORTED},
    TASK_SOURCE_QUALITY: {"scope": SCOPE_CAPABILITY_SCOPED_SUPPORTED},
    TASK_TAGS_CORPUS_RANK: {"scope": SCOPE_CAPABILITY_GLOBAL_ONLY},
    TASK_TAGS_COOC_RANK: {"scope": SCOPE_CAPABILITY_GLOBAL_ONLY},
    TASK_TAGS_EMBED_RANK: {"scope": SCOPE_CAPABILITY_GLOBAL_ONLY},
    TASK_TAGS_LLM_RANK: {"scope": SCOPE_CAPABILITY_GLOBAL_ONLY},
}

# Task types whose queue identity includes their scope, so that scoring one
# category or grouping one post and then another queues independent runs
# instead of silently replacing the first scope.
SCOPE_KEYED_TASK_TYPES: Set[int] = {
    TASK_POST_QUALITY,
    TASK_SOURCE_QUALITY,
    TASK_POST_GROUPING,
}

# Task types that carry their scope onto the task doc even when the caller
# passed no explicit scope.
SCOPE_CARRYING_TASK_TYPES: Tuple[int, ...] = (
    TASK_POST_GROUPING,
    TASK_POST_GROUPING_BATCH,
    TASK_POST_GROUPING_CLEANUP,
    TASK_ANTHOLOGY,
    TASK_TOPIC_MERGE,
    TASK_POST_QUALITY,
    TASK_SOURCE_QUALITY,
)


def get_task_scope_capability(task_type: int) -> str:
    return TASK_SCOPE_REGISTRY.get(task_type, {}).get(
        "scope", SCOPE_CAPABILITY_GLOBAL_ONLY
    )


def get_task_scope_hint(task_type: int) -> str:
    if task_type in (TASK_POST_GROUPING, TASK_POST_GROUPING_BATCH):
        return "incremental; supports scope"
    if task_type == TASK_POST_GROUPING_CLEANUP:
        return "reprocesses selected scope"
    if task_type == TASK_POST_QUALITY:
        return "incremental; supports scope"
    if task_type == TASK_SOURCE_QUALITY:
        return "rolls up scored posts; supports scope"
    capability = get_task_scope_capability(task_type)
    if capability == SCOPE_CAPABILITY_SCOPED_SUPPORTED:
        return "supports scoped reprocess"
    return "global only"


POST_NOT_IN_PROCESSING = 0
TASK_NOT_IN_PROCESSING = 0
TASK_FREEZED = -1
TAG_NOT_IN_PROCESSING = 0
POST_GROUPING_NOT_IN_PROCESSING = 0
# An item-level ``processing`` lock (posts/tags) older than this is
# considered leaked by a crashed worker and becomes claimable again.
ITEM_LOCK_MAX_AGE_SECONDS = 3600.0
MAX_EXTERNAL_ERROR_LENGTH = 1000
MAX_TOPIC_MERGE_FAILED_ATTEMPTS = 3
EXTERNAL_WORKER_ALLOWED_TASK_TYPES: Set[int] = {
    TASK_POST_GROUPING,
    TASK_TAG_CLASSIFICATION,
}


def build_telegram_read_state_task(user_sid: str) -> Dict[str, Any]:
    """Build the queue payload for a full Telegram read-state sync."""
    task_doc: Dict[str, Any] = {
        "user": user_sid,
        "id": "",
        "processing": TASK_NOT_IN_PROCESSING,
        "type": TASK_MARK_TELEGRAM,
        "provider": data_providers.TELEGRAM,
    }
    return {
        "type": TASK_MARK_TELEGRAM,
        "user": user_sid,
        "data": [task_doc],
    }


# Per-type lease durations (seconds). Long-lived model/merge tasks get a much
# longer lease than incremental download/conversion tasks. Types not listed
# here fall back to ``DEFAULT_LEASE_SECONDS`` from ``rsstag.task_state``.
TASK_LEASE_SECONDS: Dict[int, float] = {
    TASK_TOPIC_MERGE: 7200.0,
    TASK_W2V: 7200.0,
    TASK_FASTTEXT: 7200.0,
    TASK_CLUSTERING: 7200.0,
    TASK_DOWNLOAD: 3600.0,
    TASK_RAW_DOWNLOAD: 3600.0,
    TASK_RAW_TO_POSTS: 3600.0,
    TASK_ANTHOLOGY: 3600.0,
    TASK_SUMMARY_TREE: 3600.0,
    TASK_FEED_REVIEW: 3600.0,
    TASK_TAGS_TOPICS: 7200.0,
    TASK_POST_QUALITY: 3600.0,
    TASK_TAGS_CORPUS_RANK: 7200.0,
    TASK_TAGS_COOC_RANK: 7200.0,
    TASK_TAGS_EMBED_RANK: 7200.0,
    TASK_TAGS_LLM_RANK: 7200.0,
}


def claimable_item_processing() -> Dict[str, Any]:
    """Match items that are idle (processing == 0) or whose lock is stale.

    Idle items always match because 0 is far below the cutoff timestamp, so
    this both claims fresh items and self-heals locks leaked by crashed
    workers without a separate sweep.
    """
    return {"$lt": time.time() - ITEM_LOCK_MAX_AGE_SECONDS}


def _format_ts(value: Any) -> str:
    """Human-readable local time for an epoch timestamp, or ``""``."""
    if not isinstance(value, (int, float)) or value <= 0:
        return ""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))


def _task_state(task: Dict[str, Any], now: float) -> str:
    """Classify a task doc into a user-facing state."""
    status: Any = task.get("status")
    processing: Any = task.get("processing", TASK_NOT_IN_PROCESSING)
    if status == TASK_STATUS_DEAD or task.get("failed"):
        return "failed"
    if status == TASK_STATUS_PAUSED or processing == TASK_FREEZED:
        return "paused"
    if status == TASK_STATUS_RUNNING or (
        status is None and isinstance(processing, (int, float)) and processing > 0
    ):
        return "processing"
    backoff_until: Any = task.get("backoff_until")
    if isinstance(backoff_until, (int, float)) and backoff_until > now:
        return "retrying" if task.get("attempts") else "waiting"
    return "queued"


def describe_task_health(task: Dict[str, Any], now: float) -> Dict[str, Any]:
    """Summarize a task doc's state and latest problem for the tasks page."""
    state: str = _task_state(task, now)
    error: str = str(task.get("error") or "") if state == "failed" else ""
    error = error or str(task.get("last_error") or "")
    return {
        "state": state,
        "error": error,
        "error_at": _format_ts(task.get("failed_at") or task.get("last_error_at")),
        "attempts": int(task.get("attempts") or 0),
        "retry_at": _format_ts(task.get("backoff_until"))
        if state in ("retrying", "waiting")
        else "",
        "can_retry": state in ("failed", "paused"),
    }


class RssTagTasks:
    indexes = ["user", "processing"]

    def __init__(self, db: MongoClient) -> None:
        self._db = db
        self._log = logging.getLogger("tasks")
        self._state = TaskStateMachine(db)
        self._posts_bath_size = 200
        self._tags_bath_size = 1000
        # One LLM call per post, so keep the claimed batch small enough that a
        # worker returns to the queue (and refreshes its lease) regularly.
        self._quality_batch_size = 20
        self._scope_filter_builders: Dict[str, Callable[[str, Dict[str, Any]], Dict[str, Any]]] = {
            SCOPE_MODE_POSTS: self._scope_filter_for_posts,
            SCOPE_MODE_FEEDS: self._scope_filter_for_feeds,
            SCOPE_MODE_CATEGORIES: self._scope_filter_for_categories,
            SCOPE_MODE_PROVIDER: self._scope_filter_for_provider,
        }

    def prepare(self) -> None:
        for index in self.indexes:
            try:
                self._db.tasks.create_index(index)
            except Exception as e:
                self._log.warning(
                    "Can`t create index %s. May be already exists. Info: %s", index, e
                )
        self._state.ensure_indexes()

    def _normalize_scope(self, scope: Optional[dict]) -> Dict[str, Any]:
        normalized: Dict[str, Any] = {
            "mode": SCOPE_MODE_ALL,
            "post_ids": [],
            "feed_ids": [],
            "category_ids": [],
            "provider": "",
        }
        if not isinstance(scope, dict):
            return normalized

        mode = scope.get("mode", SCOPE_MODE_ALL)
        if mode not in SUPPORTED_SCOPE_MODES:
            mode = SCOPE_MODE_ALL
        normalized["mode"] = mode

        for ids_key in ("post_ids", "feed_ids", "category_ids"):
            ids = scope.get(ids_key, [])
            if isinstance(ids, list):
                normalized[ids_key] = [str(value) for value in ids if value]

        provider = scope.get("provider", "")
        if isinstance(provider, str):
            normalized["provider"] = provider.strip()

        return normalized

    def validate_task_scope(self, task_type: int, scope: Optional[dict]) -> Tuple[bool, str]:
        normalized = self._normalize_scope(scope)
        capability = get_task_scope_capability(task_type)

        if capability == SCOPE_CAPABILITY_GLOBAL_ONLY and normalized["mode"] != SCOPE_MODE_ALL:
            return (
                False,
                f"Task {task_type} is global-only and does not support scope mode '{normalized['mode']}'.",
            )

        required_field = SCOPE_REQUIREMENTS.get(normalized["mode"])
        if required_field and not normalized.get(required_field[0]):
            return False, required_field[1]

        return True, ""

    def _scope_filter_for_posts(self, _owner: str, scope: Dict[str, Any]) -> Dict[str, Any]:
        return {"pid": {"$in": scope.get("post_ids", [])}}

    def _scope_filter_for_feeds(self, _owner: str, scope: Dict[str, Any]) -> Dict[str, Any]:
        return {"feed_id": {"$in": list(scope.get("feed_ids", []))}}

    def _scope_filter_for_categories(self, owner: str, scope: Dict[str, Any]) -> Dict[str, Any]:
        feed_ids = self._resolve_scope_feed_ids(owner, scope)
        return {"feed_id": {"$in": feed_ids}}

    def _scope_filter_for_provider(self, _owner: str, scope: Dict[str, Any]) -> Dict[str, Any]:
        provider = scope.get("provider")
        if not provider:
            return {}
        return {"provider": provider}

    def mark_task_failed(self, task_id: Any, error: str) -> None:
        self._db.tasks.update_one(
            {"_id": task_id},
            {
                "$set": {
                    "status": TASK_STATUS_DEAD,
                    "processing": TASK_FREEZED,
                    "failed": True,
                    "failed_at": time.time(),
                    "error": error,
                }
            },
        )

    def _resolve_scope_feed_ids(self, owner: str, scope: Dict[str, Any]) -> List[str]:
        mode = scope.get("mode")
        if mode == SCOPE_MODE_FEEDS:
            return list(scope.get("feed_ids", []))
        if mode != SCOPE_MODE_CATEGORIES:
            return []

        category_ids = list(scope.get("category_ids", []))
        if not category_ids:
            return []

        feeds = self._db.feeds.find(
            {"owner": owner, "category_id": {"$in": category_ids}},
            projection={"feed_id": True},
        )
        return [feed.get("feed_id") for feed in feeds if feed.get("feed_id")]

    def _build_post_scope_predicate(self, owner: str, task_doc: dict) -> Dict[str, Any]:
        query: Dict[str, Any] = {"owner": owner}
        scope: Dict[str, Any] = self._normalize_scope(task_doc.get("scope"))
        mode = scope["mode"]
        builder = self._scope_filter_builders.get(mode)
        if builder:
            query.update(builder(owner, scope))

        return query

    def _count_pending_grouping_posts(self, owner: str, task_doc: dict) -> int:
        scope_query = self._build_post_scope_predicate(owner, task_doc)
        return self._db.posts.count_documents({**scope_query, "grouping": {"$exists": False}})

    def _exclude_posts_with_existing_groupings(
        self, owner: str, posts: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Backfill grouping markers and return only posts without persisted topics."""
        post_ids: List[Any] = [
            post.get("pid") for post in posts if post.get("pid") is not None
        ]
        existing_post_ids: Set[str] = RssTagPostGrouping(
            self._db
        ).get_existing_post_ids(owner, post_ids)
        if not existing_post_ids:
            return posts

        processed_ids: List[Any] = [
            post["_id"]
            for post in posts
            if str(post.get("pid")) in existing_post_ids
        ]
        if processed_ids:
            self._db.posts.update_many(
                {"_id": {"$in": processed_ids}},
                {
                    "$set": {
                        "grouping": 1,
                        "processing": POST_NOT_IN_PROCESSING,
                    }
                },
            )
            self._log.info(
                "Skipped %d already-grouped post(s) for owner %s",
                len(processed_ids),
                owner,
            )

        return [
            post
            for post in posts
            if str(post.get("pid")) not in existing_post_ids
        ]

    def resolve_scope_feed_ids(self, owner: str, task_doc: dict) -> List[str]:
        """Distinct feed ids covered by a task's scope.

        Derived from the posts predicate rather than the feeds collection so
        every scope mode resolves the same way, including ``posts`` and
        ``provider`` which have no direct feeds query.
        """
        scope_query = self._build_post_scope_predicate(owner, task_doc)
        try:
            feed_ids = self._db.posts.distinct("feed_id", scope_query)
        except Exception as e:
            self._log.error("Can`t resolve scope feed ids for %s. Info: %s", owner, e)
            return []
        return [feed_id for feed_id in feed_ids if feed_id]

    def _count_pending_quality_posts(self, owner: str, task_doc: dict) -> int:
        scope_query = self._build_post_scope_predicate(owner, task_doc)
        return self._db.posts.count_documents(
            {**scope_query, "quality": {"$exists": False}}
        )

    def _count_pending_anthologies(self, owner: str) -> int:
        return self._db.anthologies.count_documents({"owner": owner, "status": "pending"})

    def _count_pending_summary_trees(self, owner: str) -> int:
        return RssTagSummaryTrees(self._db).count_pending(owner)

    def _claim_summary_tree(self, task: dict, user_task: dict) -> Any:
        """Claim the oldest pending tree; complete the queue task when none is left."""
        data = RssTagSummaryTrees(self._db).claim_next(task["user"]["sid"])
        if data:
            self._state.release(user_task["_id"])
            return data
        task["type"] = TASK_NOOP
        if self._count_pending_summary_trees(task["user"]["sid"]) == 0:
            self._state.complete(user_task["_id"])
        else:
            self._state.release(user_task["_id"])
        return None

    def _claim_feed_review(self, task: dict, user_task: dict) -> Any:
        """Claim the oldest pending review; complete the queue task when none is left."""
        reviews = RssTagFeedReviews(self._db)
        owner: str = task["user"]["sid"]
        data = reviews.claim_next(owner)
        if data:
            self._state.release(user_task["_id"])
            return data
        task["type"] = TASK_NOOP
        if reviews.count_pending(owner) == 0:
            self._state.complete(user_task["_id"])
        else:
            self._state.release(user_task["_id"])
        return None

    def _count_pending_topic_merge_docs(self, owner: str, task_doc: dict) -> int:
        scope: Dict[str, Any] = self._normalize_scope(task_doc.get("scope"))
        query: Optional[Dict[str, Any]] = build_pending_topic_merge_query(
            owner, scope, RssTagPostGrouping(self._db)
        )
        if query is None:
            return 0
        return self._db.post_grouping.count_documents(query)

    def _find_pending_grouping_post(
        self,
        owner: str,
        task_doc: dict,
        extra_query: Optional[Dict[str, Any]] = None,
        claim_set: Optional[Dict[str, Any]] = None,
    ) -> Optional[dict]:
        query: Dict[str, Any] = {
            **self._build_post_scope_predicate(owner, task_doc),
            "grouping": {"$exists": False},
        }
        if extra_query:
            query.update(extra_query)

        update = {"$set": claim_set} if claim_set else None
        while True:
            candidate: Optional[dict] = self._db.posts.find_one(query)
            if not candidate:
                return None

            pending_posts: List[Dict[str, Any]] = (
                self._exclude_posts_with_existing_groupings(owner, [candidate])
            )
            if not pending_posts:
                continue

            if not update:
                return candidate

            claim_query: Dict[str, Any] = {**query, "_id": candidate["_id"]}
            claimed_post: Optional[dict] = self._db.posts.find_one_and_update(
                claim_query, update
            )
            if claimed_post:
                return claimed_post

    def add_task(self, data: dict, manual: bool = True) -> Optional[bool]:
        result = True
        if data and "type" in data:
            try:
                normalized_scope = self._normalize_scope(data.get("scope"))
                is_scope_valid, scope_error = self.validate_task_scope(data["type"], normalized_scope)
                if not is_scope_valid:
                    self._log.warning(
                        "Can`t add task %s for user %s. Invalid scope: %s",
                        data["type"],
                        data.get("user", ""),
                        scope_error,
                    )
                    return False

                if data["type"] == TASK_DOWNLOAD:
                    # Key on (user, type, provider) so a download task never
                    # collides with the TASK_RAW_DOWNLOAD doc for the same
                    # user+provider. Old docs still match because they carry
                    # the type field.
                    result = self._state.enqueue(
                        {
                            "user": data["user"],
                            "type": TASK_DOWNLOAD,
                            "provider": data.get("provider", ""),
                        },
                        {
                            "host": data["host"],
                            "manual": manual,
                            "selection": data.get("selection", {}),
                            "provider": data.get("provider", ""),
                            "user": data["user"],
                            "type": TASK_DOWNLOAD,
                        },
                    )
                elif data["type"] == TASK_FEEDS_LIST:
                    # One sources-list refresh per (user, provider). Keyed by
                    # type as well so it never collides with the download docs
                    # for the same user+provider.
                    result = self._state.enqueue(
                        {
                            "user": data["user"],
                            "type": TASK_FEEDS_LIST,
                            "provider": data.get("provider", ""),
                        },
                        {
                            "user": data["user"],
                            "type": TASK_FEEDS_LIST,
                            "host": data.get("host", ""),
                            "manual": manual,
                            "provider": data.get("provider", ""),
                        },
                    )
                elif data["type"] == TASK_RAW_DOWNLOAD:
                    # One incremental raw-download task per (user, provider):
                    # re-adding it on a schedule must not pile up duplicates.
                    # Keyed by type too so it never collides with the regular
                    # TASK_DOWNLOAD doc for the same user+provider.
                    result = self._state.enqueue(
                        {
                            "user": data["user"],
                            "type": TASK_RAW_DOWNLOAD,
                            "provider": data.get("provider", ""),
                        },
                        {
                            "user": data["user"],
                            "type": TASK_RAW_DOWNLOAD,
                            "host": data.get("host", ""),
                            "manual": manual,
                            "selection": data.get("selection", {}),
                            "provider": data.get("provider", ""),
                        },
                    )
                elif data["type"] == TASK_RAW_TO_POSTS:
                    # One conversion task per (user, provider). Keyed by type
                    # so it never collides with the download/raw-download
                    # docs for the same user+provider.
                    result = self._state.enqueue(
                        {
                            "user": data["user"],
                            "type": TASK_RAW_TO_POSTS,
                            "provider": data.get("provider", ""),
                        },
                        {
                            "user": data["user"],
                            "type": TASK_RAW_TO_POSTS,
                            "host": data.get("host", ""),
                            "manual": manual,
                            "provider": data.get("provider", ""),
                        },
                    )
                elif data["type"] in [TASK_MARK, TASK_MARK_TELEGRAM]:
                    if data["data"]:
                        # Many docs per user is intended for mark tasks; just
                        # normalize each so it carries the state-machine fields.
                        for doc in data["data"]:
                            doc.setdefault("processing", TASK_NOT_IN_PROCESSING)
                            doc.setdefault("attempts", 0)
                            self._normalize_mark_status(doc)
                        self._db.tasks.insert_many(data["data"])
                    else:
                        result = False
                else:
                    fields = {
                        "user": data["user"],
                        "type": data["type"],
                        "manual": manual,
                        "provider": data.get("provider", ""),
                    }
                    if (
                        data.get("scope") is not None
                        or data["type"] in SCOPE_CARRYING_TASK_TYPES
                    ):
                        fields["scope"] = normalized_scope
                    for key in data:
                        if key not in fields and key != "processing":
                            fields[key] = data[key]
                    task_key: Dict[str, Any] = {
                        "user": data["user"],
                        "type": data["type"],
                    }
                    if data["type"] in SCOPE_KEYED_TASK_TYPES:
                        scope_key = build_scope_key(normalized_scope)
                        task_key["scope_key"] = scope_key
                        fields["scope_key"] = scope_key
                    result = self._state.enqueue(task_key, fields)
            except Exception as e:
                result = None
                self._log.warning(
                    "Can`t add task %s for user %s. Info: %s",
                    data["type"],
                    data["user"],
                    e,
                )
        else:
            result = False
            self._log.warning("Can`t add task. Bad task data: %s", data)

        return result

    @staticmethod
    def _normalize_mark_status(doc: Dict[str, Any]) -> Dict[str, Any]:
        """Keep a mark payload's read flag from shadowing the task status.

        Mark payloads carry ``status`` as a boolean: the read state the
        provider must apply. The state machine stores its own lifecycle
        ``status`` string on the very same doc, and mark tasks are inserted
        directly instead of going through ``enqueue``. A boolean left in place
        matches none of the ``claimable_filter`` branches, so the task could
        never be claimed and sat in the queue forever. Move the flag to
        ``mark_status`` and hand ``status`` back to the state machine.
        """
        if isinstance(doc.get("status"), bool):
            doc["mark_status"] = doc["status"]
        doc["status"] = TASK_STATUS_PENDING
        return doc

    @staticmethod
    def _mark_task_data(user_task: Dict[str, Any]) -> Dict[str, Any]:
        """Provider payload for a mark task, with the read flag under ``status``.

        Providers read ``data["status"]`` (see bazqux/gmail ``mark``), so the
        boolean has to be put back where they expect it. It must never stay the
        lifecycle string, which is truthy and would mark unread posts as read.
        """
        data = dict(user_task)
        data["status"] = bool(data.get("mark_status", True))
        return data

    def get_task(self, users: RssTagUsers) -> dict:
        task = {"type": TASK_NOOP, "user": None, "data": None, "_id": ""}
        try:
            # Claim one task atomically via the state machine. It samples the
            # claimable set so no single large task monopolizes the workers.
            user_task = self._state.claim()
            if not user_task:
                return task

            # Give long-lived task types a per-type lease so their claim is not
            # reclaimed mid-run by the stale-lease path in ``claim``.
            lease = TASK_LEASE_SECONDS.get(user_task["type"])
            if lease is not None:
                self._state.renew(user_task["_id"], lease)

            user = users.get_by_sid(user_task["user"])
            if not user:
                # Claim already set processing; release so the task is not
                # deadlocked forever when the owning user document is missing.
                self._state.release(user_task["_id"])
                return task

            task.update(user_task)
            task["user"] = user
            task["_id"] = user_task["_id"]
            task["type"] = user_task["type"]
            task["manual"] = user_task.get("manual", False)
            task["batch"] = user_task.get("batch", {})
            is_scope_valid, scope_error = self.validate_task_scope(
                user_task["type"], user_task.get("scope")
            )
            if not is_scope_valid:
                self._log.warning(
                    "Ignoring invalid task+scope combination. task_id=%s type=%s user=%s error=%s",
                    user_task.get("_id"),
                    user_task.get("type"),
                    user_task.get("user"),
                    scope_error,
                )
                self.mark_task_failed(user_task["_id"], scope_error)
                task["type"] = TASK_NOOP
                return task
            data = user_task
            if user_task["type"] in (TASK_MARK, TASK_MARK_TELEGRAM):
                data = self._mark_task_data(user_task)
            elif user_task["type"] == TASK_TAGS:
                data = []
                ps = self._db.posts.find(
                    {
                        "owner": task["user"]["sid"],
                        "tags": [],
                        "processing": claimable_item_processing(),
                    }
                ).limit(self._posts_bath_size)
                ids = []
                for p in ps:
                    data.append(p)
                    ids.append(p["_id"])
                unlock_task = True
                if ids:
                    self._db.posts.update_many(
                        {"_id": {"$in": ids}},
                        {"$set": {"processing": time.time()}},
                    )
                else:
                    task["type"] = TASK_NOOP
                    psc = self._db.posts.count_documents(
                        {
                            "owner": task["user"]["sid"],
                            "tags": [],
                        }
                    )
                    if psc == 0:
                        self._state.complete(user_task["_id"])
                        unlock_task = False
                if unlock_task:
                    self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_POST_GROUPING:
                data = []
                owner: str = task["user"]["sid"]
                scope_query = self._build_post_scope_predicate(owner, user_task)
                post: Optional[dict] = self._find_pending_grouping_post(
                    owner,
                    user_task,
                    extra_query={"processing": claimable_item_processing()},
                    claim_set={"processing": time.time()},
                )
                ids: List[Any] = []
                if post:
                    data.append(post)
                    ids.append(post["_id"])
                unlock_task = True
                if not ids:
                    task["type"] = TASK_NOOP
                    psc = self._db.posts.count_documents(
                        {**scope_query, "grouping": {"$exists": False}}
                    )
                    if psc == 0:
                        self._state.complete(user_task["_id"])
                        unlock_task = False
                if unlock_task:
                    self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_POST_GROUPING_BATCH:
                data = []
                scope_query = self._build_post_scope_predicate(task["user"]["sid"], user_task)
                unlock_task = True
                batch_state = user_task.get("batch", {})
                batch_ids = batch_state.get("item_ids", [])
                ids = []
                if batch_ids:
                    ids = [
                        ObjectId(tag_id) if isinstance(tag_id, str) else tag_id
                        for tag_id in batch_ids
                    ]
                    ps = self._db.posts.find({"_id": {"$in": ids}, **scope_query})
                    for p in ps:
                        data.append(p)
                else:
                    ps = self._db.posts.find(
                        {
                            **scope_query,
                            "grouping": {"$exists": False},
                            "processing": claimable_item_processing(),
                        }
                    ).limit(10000)
                    for p in ps:
                        data.append(p)
                    data = self._exclude_posts_with_existing_groupings(
                        task["user"]["sid"], data
                    )
                    ids = [post["_id"] for post in data]
                    if ids:
                        self._db.posts.update_many(
                            {"_id": {"$in": ids}},
                            {"$set": {"processing": time.time()}},
                        )
                    else:
                        task["type"] = TASK_NOOP
                        psc = self._db.posts.count_documents(
                            {
                                **scope_query,
                                "grouping": {"$exists": False},
                            }
                        )
                        if psc == 0:
                            self._state.complete(user_task["_id"])
                            unlock_task = False
                if unlock_task:
                    self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_POST_GROUPING_CLEANUP:
                data = []
                self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_TOPIC_MERGE:
                pending_docs: int = self._count_pending_topic_merge_docs(
                    task["user"]["sid"], user_task
                )
                if pending_docs == 0:
                    task["type"] = TASK_NOOP
                    self._state.complete(user_task["_id"])
                data = {"pending_topic_groupings": pending_docs}
            elif user_task["type"] == TASK_ANTHOLOGY:
                run_id: str = uuid.uuid4().hex
                data = self._db.anthologies.find_one_and_update(
                    {"owner": task["user"]["sid"], "status": "pending"},
                    {
                        "$set": {
                            "status": "processing",
                            "run_id": run_id,
                            "stage": None,
                            "error": None,
                            "updated_at": time.time(),
                        }
                    },
                    sort=[("created_at", 1)],
                    return_document=ReturnDocument.AFTER,
                )
                unlock_task = True
                if not data:
                    task["type"] = TASK_NOOP
                    if self._count_pending_anthologies(task["user"]["sid"]) == 0:
                        self._state.complete(user_task["_id"])
                        unlock_task = False
                if unlock_task:
                    self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_SUMMARY_TREE:
                data = self._claim_summary_tree(task, user_task)
            elif user_task["type"] == TASK_FEED_REVIEW:
                data = self._claim_feed_review(task, user_task)
            elif user_task["type"] == TASK_TAGS_RANK:
                data = []
                tags_dt = self._db.tags.find(
                    {
                        **pending_base_rank_query(task["user"]["sid"]),
                        "processing": claimable_item_processing(),
                    },
                    projection={"tag": True, "posts_count": True, "freq": True},
                ).limit(self._tags_bath_size)
                ids = []
                for tag_dt in tags_dt:
                    data.append(tag_dt)
                    ids.append(tag_dt["_id"])
                if ids:
                    self._db.tags.update_many(
                        {"_id": {"$in": ids}},
                        {"$set": {"processing": time.time()}},
                    )
                    self._state.release(user_task["_id"])
                else:
                    task["type"] = TASK_NOOP
                    pending: int = self._db.tags.count_documents(
                        pending_base_rank_query(task["user"]["sid"])
                    )
                    if pending == 0:
                        self._state.complete(user_task["_id"])
                    else:
                        self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_NER:
                data = []
                ps = self._db.posts.find(
                    {
                        "owner": task["user"]["sid"],
                        "ner": {"$exists": False},
                        "processing": claimable_item_processing(),
                    }
                ).limit(self._posts_bath_size)
                ids = []
                for p in ps:
                    data.append(p)
                    ids.append(p["_id"])
                unlock_task = True
                if ids:
                    self._db.posts.update_many(
                        {"_id": {"$in": ids}},
                        {"$set": {"processing": time.time()}},
                    )
                else:
                    task["type"] = TASK_NOOP
                    psc = self._db.posts.count_documents(
                        {"owner": task["user"]["sid"], "ner": {"$exists": False}}
                    )
                    if psc == 0:
                        self._state.complete(user_task["_id"])
                        unlock_task = False
                if unlock_task:
                    self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_POST_QUALITY:
                data = []
                owner = task["user"]["sid"]
                scope_query = self._build_post_scope_predicate(owner, user_task)
                ps = self._db.posts.find(
                    {
                        **scope_query,
                        "quality": {"$exists": False},
                        "processing": claimable_item_processing(),
                    }
                ).limit(self._quality_batch_size)
                ids = []
                for p in ps:
                    data.append(p)
                    ids.append(p["_id"])
                unlock_task = True
                if ids:
                    self._db.posts.update_many(
                        {"_id": {"$in": ids}},
                        {"$set": {"processing": time.time()}},
                    )
                else:
                    task["type"] = TASK_NOOP
                    if self._count_pending_quality_posts(owner, user_task) == 0:
                        self._state.complete(user_task["_id"])
                        unlock_task = False
                if unlock_task:
                    self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_TAG_CLASSIFICATION_BATCH:
                data = []
                unlock_task = True
                batch_state = user_task.get("batch", {})
                batch_ids = batch_state.get("item_ids", [])
                ids = []
                if batch_ids:
                    ids = [
                        ObjectId(tag_id) if isinstance(tag_id, str) else tag_id
                        for tag_id in batch_ids
                    ]
                    tags_dt = self._db.tags.find({"_id": {"$in": ids}})
                    for tag_dt in tags_dt:
                        data.append(tag_dt)
                else:
                    tags_dt = self._db.tags.find(
                        {
                            "owner": task["user"]["sid"],
                            "classifications": {"$exists": False},
                            "processing": claimable_item_processing(),
                        }
                    ).limit(10000)
                    for tag_dt in tags_dt:
                        data.append(tag_dt)
                        ids.append(tag_dt["_id"])
                    if ids:
                        self._db.tags.update_many(
                            {"_id": {"$in": ids}},
                            {"$set": {"processing": time.time()}},
                        )
                    else:
                        task["type"] = TASK_NOOP
                        psc = self._db.tags.count_documents(
                            {
                                "owner": task["user"]["sid"],
                                "classifications": {"$exists": False},
                            }
                        )
                        if psc == 0:
                            self._state.complete(user_task["_id"])
                            unlock_task = False
                if unlock_task:
                    self._state.release(user_task["_id"])
            elif user_task["type"] == TASK_TAG_CLASSIFICATION:
                data = []
                unlock_task = True
                tags_dt = self._db.tags.find(
                    {
                        "owner": task["user"]["sid"],
                        "classifications": {"$exists": False},
                        "processing": claimable_item_processing(),
                    }
                ).limit(self._tags_bath_size)
                ids = []
                for tag_dt in tags_dt:
                    data.append(tag_dt)
                    ids.append(tag_dt["_id"])
                if ids:
                    self._db.tags.update_many(
                        {"_id": {"$in": ids}},
                        {"$set": {"processing": time.time()}},
                    )
                else:
                    task["type"] = TASK_NOOP
                    psc = self._db.tags.count_documents(
                        {
                            "owner": task["user"]["sid"],
                            "classifications": {"$exists": False},
                        }
                    )
                    if psc == 0:
                        self._state.complete(user_task["_id"])
                        unlock_task = False
                if unlock_task:
                    self._state.release(user_task["_id"])

            """if task_type == TASK_WORDS:
                if task['type'] == TASK_NOOP:
                    data = db.tags.find_one_and_update(
                        {
                            'processing': TASK_NOT_IN_PROCESSING,
                            'worded': {'$exists': False}
                        },
                        {'$set': {'processing': time.time()}}
                    )
                    if data and (data['processing'] == TASK_NOT_IN_PROCESSING):
                        task['type'] = TASK_WORDS"""
            task["data"] = data
        except Exception as e:
            task["type"] = TASK_NOOP
            self._log.error("Worker can`t get tasks: %s", e)

        # self._log.info('Get task: %s', task)
        return task

    def remove_task(self, _id) -> Optional[bool]:
        try:
            if isinstance(_id, str):
                _id = ObjectId(_id)
            self._db.tasks.delete_one({"_id": _id})
            result = True
        except Exception as e:
            result = None
            self._log.error("Remove tasks: %s. Info: %s", _id, e)

        return result

    def release_failed_task(
        self,
        task: dict,
        error: str = "",
        attempt_field: Literal["attempts", "poll_attempts"] = "attempts",
    ) -> bool:
        """Unlock a failed task for retry, freezing it after too many attempts.

        Generic over task type: the retry budget is read from the task's own
        ``max_failed_attempts`` field, falling back to
        ``MAX_TOPIC_MERGE_FAILED_ATTEMPTS`` only because topic-merge is the sole
        caller today. Other task types adopting this should set
        ``max_failed_attempts`` on the task doc rather than rely on that default.

        ``poll_attempts`` counts consecutive polling errors independently of
        the default retry budget for submissions and remote execution failures.
        """
        task_id: Any = task.get("_id")
        if not task_id:
            return False

        return self._state.fail(
            task,
            error or f"Task handler returned false for type {task.get('type')}",
            max_attempts=int(
                task.get("max_failed_attempts", MAX_TOPIC_MERGE_FAILED_ATTEMPTS)
            ),
            attempt_field=attempt_field,
        )

    def defer_task(
        self,
        task: dict,
        next_run_at: float,
        reset_poll_attempts: bool = False,
        reason: str = "",
    ) -> bool:
        """Re-queue a healthy task to run after ``next_run_at``.

        No attempt is consumed; see ``TaskStateMachine.defer``.
        """
        return self._state.defer(
            task, next_run_at, reset_poll_attempts=reset_poll_attempts, reason=reason
        )

    def retry_task(self, user_id: str, task_id: Any) -> bool:
        """Return a user's failed or paused task to the queue."""
        try:
            if isinstance(task_id, str):
                task_id = ObjectId(task_id)
        except Exception as e:
            self._log.warning("Can`t retry task %s. Bad id: %s", task_id, e)
            return False
        return self._state.resume_task(user_id, task_id)

    def dead_letter_task(self, task: dict, error: str) -> bool:
        """Dead-letter a task immediately for a non-retryable failure.

        Unlike ``mark_task_failed`` this is guarded (never overrides a paused
        task), truncates the error and never raises.
        """
        return self._state.dead_letter(task, error)

    def release_stale_tasks(self, max_age_seconds: float) -> int:
        """Reclaim LEGACY tasks whose ``processing`` lock is a stale timestamp.

        This is a safety net for legacy (status-less) docs only. New-style docs
        carry a ``status`` field and self-heal through lease expiry in
        ``TaskStateMachine.claim``; blindly resetting ``processing`` on a
        status-bearing doc would desync the two representations, so the query is
        restricted with ``status: {"$exists": False}``.

        Some legacy task types stayed claimed for a whole agent run instead of
        being unlocked immediately. If the worker crashed mid-run the lock was
        never released and the task deadlocked. This resets any legacy lock that
        is a positive timestamp older than ``max_age_seconds`` back to
        TASK_NOT_IN_PROCESSING. Frozen (TASK_FREEZED == -1) and idle
        (TASK_NOT_IN_PROCESSING == 0) tasks are never touched because the
        ``$gt: 0`` bound excludes them.
        """
        try:
            cutoff: float = time.time() - max_age_seconds
            result = self._db.tasks.update_many(
                {
                    "status": {"$exists": False},
                    "processing": {"$gt": TASK_NOT_IN_PROCESSING, "$lt": cutoff},
                },
                {"$set": {"processing": TASK_NOT_IN_PROCESSING}},
            )
            reclaimed: int = int(result.modified_count)
            if reclaimed:
                self._log.info(
                    "Reclaimed %d stale task lock(s) older than %.0fs",
                    reclaimed,
                    max_age_seconds,
                )
            return reclaimed
        except Exception as e:
            self._log.error("Can`t reclaim stale task locks. Info: %s", e)
            return 0

    def finish_task(self, task: dict) -> bool:
        remove_task = True
        try:
            if task["type"] == TASK_TAGS:
                remove_task = False
                updates = []
                for post in task["data"]:
                    updates.append(
                        UpdateOne(
                            {"_id": post["_id"]},
                            {"$set": {"processing": POST_NOT_IN_PROCESSING}},
                        )
                    )
                self._db.posts.bulk_write(updates, ordered=False)
                """elif task['type'] == TASK_WORDS:
                    self._db.tags.find_one_and_update(
                        {'_id': task['data']['_id']},
                        {'$set': {
                            'processing': POST_NOT_IN_PROCESSING,
                            'worded': True
                        }}
                    )"""
            elif task["type"] == TASK_TAGS_RANK:
                remove_task = False
                updates = []
                for tag in task["data"]:
                    updates.append(
                        UpdateOne(
                            {"_id": tag["_id"]},
                            {"$set": {"processing": TAG_NOT_IN_PROCESSING}},
                        )
                    )
                self._db.tags.bulk_write(updates, ordered=False)
            elif task["type"] == TASK_NER:
                remove_task = False
                updates = []
                for post in task["data"]:
                    updates.append(
                        UpdateOne(
                            {"_id": post["_id"]},
                            {"$set": {"processing": POST_NOT_IN_PROCESSING, "ner": 1}},
                        )
                    )
                self._db.posts.bulk_write(updates, ordered=False)
            elif task["type"] == TASK_POST_GROUPING:
                # The handler owns success/skip markers and per-post retries.
                # Finishing a scan step must not mark retryable posts grouped.
                remove_task = False
                updates = []
                for post in task["data"]:
                    updates.append(
                        UpdateOne(
                            {"_id": post["_id"]},
                            {
                                "$set": {
                                    "processing": POST_NOT_IN_PROCESSING,
                                }
                            },
                        )
                    )
                self._db.posts.bulk_write(updates, ordered=False)
            elif task["type"] == TASK_POST_QUALITY:
                # The handler writes each post's own ``quality`` marker, so all
                # this has to do is drop the item locks and keep the task in the
                # queue for the next batch.
                remove_task = False
                updates = []
                for post in task["data"]:
                    updates.append(
                        UpdateOne(
                            {"_id": post["_id"]},
                            {"$set": {"processing": POST_NOT_IN_PROCESSING}},
                        )
                    )
                if updates:
                    self._db.posts.bulk_write(updates, ordered=False)
            elif task["type"] == TASK_TAG_CLASSIFICATION:
                remove_task = False
                updates = []
                for tag in task["data"]:
                    updates.append(
                        UpdateOne(
                            {"_id": tag["_id"]},
                            {"$set": {"processing": TAG_NOT_IN_PROCESSING}},
                        )
                    )
                self._db.tags.bulk_write(updates, ordered=False)
            elif task["type"] == TASK_POST_GROUPING_BATCH:
                batch_state = self._persisted_batch_state(task)
                batch_status = batch_state.get("status", "")
                if batch_status == BatchTaskStatus.COMPLETED.value:
                    remove_task = True
                else:
                    remove_task = False
                updates = []
                for post in task["data"]:
                    if batch_status == BatchTaskStatus.FAILED.value:
                        # Batch failed - only reset processing, don't mark as grouped
                        updates.append(
                            UpdateOne(
                                {"_id": post["_id"]},
                                {"$set": {"processing": POST_NOT_IN_PROCESSING}},
                            )
                        )
                    else:
                        updates.append(
                            UpdateOne(
                                {"_id": post["_id"]},
                                {
                                    "$set": {
                                        "processing": POST_NOT_IN_PROCESSING,
                                        "grouping": 1,
                                    }
                                },
                            )
                        )
                if updates:
                    self._db.posts.bulk_write(updates, ordered=False)
            elif task["type"] == TASK_TAG_CLASSIFICATION_BATCH:
                batch_state = self._persisted_batch_state(task)
                batch_status = batch_state.get("status", "")
                if batch_status == BatchTaskStatus.COMPLETED.value:
                    remove_task = True
                else:
                    remove_task = False
                updates = []
                for tag in task["data"]:
                    updates.append(
                        UpdateOne(
                            {"_id": tag["_id"]},
                            {"$set": {"processing": TAG_NOT_IN_PROCESSING}},
                        )
                    )
                if updates:
                    self._db.tags.bulk_write(updates, ordered=False)
            elif task["type"] == TASK_ANTHOLOGY:
                remove_task = self._count_pending_anthologies(task["user"]["sid"]) == 0
            elif task["type"] == TASK_SUMMARY_TREE:
                remove_task = self._count_pending_summary_trees(task["user"]["sid"]) == 0
            elif task["type"] == TASK_FEED_REVIEW:
                remove_task = (
                    RssTagFeedReviews(self._db).count_pending(task["user"]["sid"]) == 0
                )
            elif task["type"] == TASK_TOPIC_MERGE:
                remove_task = (
                    self._count_pending_topic_merge_docs(task["user"]["sid"], task) == 0
                )
                if not remove_task:
                    # Keep the long-lived task in the queue, but always clear
                    # the claim so another worker can pick it up. The failure
                    # budget is cleared at the tail for every batch-continuation
                    # path.
                    self._state.release(task["_id"])
            if remove_task:
                self._state.complete(task["_id"])
            else:
                # Intermittent failures during a long batch run must not
                # accumulate toward the dead-letter threshold.
                self._clear_failure_budget(task["_id"])

            result = True
        except Exception as e:
            result = False
            task_id = task.get("_id", "unknown") if isinstance(task, dict) else "unknown"
            task_type = task.get("type") if isinstance(task, dict) else None
            self._log.error(
                "Can`t finish task %s, type %s. Info: %s",
                task_id,
                task_type,
                e,
            )

        return result

    def _persisted_batch_state(self, task: dict) -> Dict[str, Any]:
        """Return the batch checkpoint as persisted by the handler.

        Batch handlers persist checkpoints explicitly and work on a copy of
        ``task["batch"]``, so the in-memory value is the state at claim time.
        Falls back to it only when the task doc no longer exists.
        """
        doc: Optional[dict] = self._db.tasks.find_one(
            {"_id": task["_id"]}, projection={"batch": True}
        )
        if doc is None:
            return dict(task.get("batch") or {})
        return dict(doc.get("batch") or {})

    def _clear_failure_budget(self, task_id: Any) -> None:
        """Clear accumulated failure bookkeeping on a task doc."""
        try:
            self._db.tasks.update_one(
                {"_id": task_id},
                {
                    "$unset": {
                        "attempts": "",
                        "poll_attempts": "",
                        "last_error": "",
                        "last_error_at": "",
                        "backoff_until": "",
                    }
                },
            )
        except Exception as e:
            self._log.error(
                "Can`t clear failure budget for task %s. Info: %s", task_id, e
            )

    def get_current_tasks(self, user_id: str) -> List[dict]:
        try:
            curr: Iterator[dict] = self._db.tasks.find({"user": user_id})
            result: List[dict] = []
            for task in curr:
                info: Dict[str, Any] = {
                    "id": str(task["_id"]),
                    "type": task["type"],
                    "title": self.get_task_title(task["type"]),
                    "provider": task.get("provider", ""),
                    "processing": task.get("processing", 0),
                }
                info.update(describe_task_health(task, time.time()))
                result.append(info)

        except Exception as e:
            result = []
            self._log.error("Can`t get user tasks states %s. Info: %s", user_id, e)

        return result

    def _is_stopped_task(self, task: dict) -> bool:
        return bool(
            task.get("failed")
            or task.get("status") in (TASK_STATUS_DEAD, TASK_STATUS_PAUSED)
            or task.get("processing") == TASK_FREEZED
        )

    def get_pending_grouping_post_ids(self, owner: str, post_ids: List[str]) -> Set[str]:
        """Ids among ``post_ids`` not grouped yet but covered by a live grouping task."""
        if not post_ids:
            return set()
        pending: Set[str] = set()
        tasks: Iterator[dict] = self._db.tasks.find(
            {
                "user": owner,
                "type": {"$in": [TASK_POST_GROUPING, TASK_POST_GROUPING_BATCH]},
            }
        )
        for task in tasks:
            if self._is_stopped_task(task):
                continue
            query: Dict[str, Any] = self._build_post_scope_predicate(owner, task)
            posts: Iterator[dict] = self._db.posts.find(
                {
                    "$and": [
                        query,
                        {"pid": {"$in": list(post_ids)}},
                        {"grouping": {"$exists": False}},
                    ]
                },
                projection={"_id": False, "pid": True},
            )
            pending.update(str(post["pid"]) for post in posts)
        return pending

    def get_post_grouping_status(self, owner: str, post_id: str) -> str:
        """Find a grouping task covering this post, including broader scopes."""
        stopped: bool = False
        tasks: Iterator[dict] = self._db.tasks.find(
            {
                "user": owner,
                "type": {"$in": [TASK_POST_GROUPING, TASK_POST_GROUPING_BATCH]},
            }
        )
        for task in tasks:
            query: Dict[str, Any] = self._build_post_scope_predicate(owner, task)
            if not self._db.posts.find_one(
                {"$and": [query, {"pid": post_id}]}, projection={"_id": True}
            ):
                continue
            if (
                task.get("failed")
                or task.get("status") in (TASK_STATUS_DEAD, TASK_STATUS_PAUSED)
                or task.get("processing") == TASK_FREEZED
            ):
                stopped = True
                continue
            return "queued"
        return "error" if stopped else "missing"

    def has_active_provider_task(self, user_id: str, provider: str) -> bool:
        """True when a download/sources-refresh of the provider can still run.

        Paused and dead tasks do not count: they never progress on their own,
        so a queue flag kept only by them is stale.
        """
        active: Optional[dict] = self._db.tasks.find_one(
            {
                "user": user_id,
                "provider": provider,
                "type": {"$in": [TASK_DOWNLOAD, TASK_FEEDS_LIST]},
                "$or": [
                    {"status": {"$in": [TASK_STATUS_PENDING, TASK_STATUS_RUNNING]}},
                    {"status": {"$exists": False}, "processing": {"$gte": 0}},
                ],
            }
        )
        return active is not None

    def get_tasks_status(self, user_id: str) -> List[dict]:
        status = []
        try:
            curr = self._db.tasks.find({"user": user_id})
            task_types = set()
            for task in curr:
                if task["type"] in task_types:
                    continue
                task_types.add(task["type"])

                processing = task.get("processing", TASK_NOT_IN_PROCESSING)
                title = self.get_task_title(task["type"])
                # Surface stuck/frozen claims in the status title so a deadlocked
                # topic-merge does not look like active work with a huge count.
                if task.get("failed") or processing == TASK_FREEZED:
                    title = f"{title} (frozen)"
                elif (
                    isinstance(processing, (int, float))
                    and processing > TASK_NOT_IN_PROCESSING
                ):
                    title = f"{title} (processing)"

                info = {
                    "type": task["type"],
                    "title": title,
                    "count": -1,
                }

                if task["type"] == TASK_TAGS:
                    info["count"] = self._db.posts.count_documents(
                        {"owner": user_id, "tags": []}
                    )
                elif task["type"] == TASK_TAGS_RANK:
                    info["count"] = self._db.tags.count_documents(
                        pending_base_rank_query(user_id)
                    )
                elif task["type"] == TASK_NER:
                    info["count"] = self._db.posts.count_documents(
                        {"owner": user_id, "ner": {"$exists": False}}
                    )
                elif task["type"] == TASK_POST_GROUPING:
                    info["count"] = self._count_pending_grouping_posts(user_id, task)
                elif task["type"] == TASK_TAG_CLASSIFICATION:
                    info["count"] = self._db.tags.count_documents(
                        {"owner": user_id, "classifications": {"$exists": False}}
                    )
                elif task["type"] == TASK_TAGS_TOPICS:
                    info["count"] = self._db.tags.count_documents(
                        {"owner": user_id, "topic_backed": {"$ne": True}}
                    )
                elif task["type"] == TASK_POST_GROUPING_BATCH:
                    info["count"] = self._count_pending_grouping_posts(user_id, task)
                elif task["type"] == TASK_TAG_CLASSIFICATION_BATCH:
                    info["count"] = self._db.tags.count_documents(
                        {"owner": user_id, "classifications": {"$exists": False}}
                    )
                elif task["type"] == TASK_ANTHOLOGY:
                    info["count"] = self._count_pending_anthologies(user_id)
                elif task["type"] == TASK_SUMMARY_TREE:
                    info["count"] = self._count_pending_summary_trees(user_id)
                elif task["type"] == TASK_FEED_REVIEW:
                    info["count"] = RssTagFeedReviews(self._db).count_pending(user_id)
                elif task["type"] == TASK_TOPIC_MERGE:
                    info["count"] = self._count_pending_topic_merge_docs(user_id, task)
                elif task["type"] == TASK_POST_QUALITY:
                    info["count"] = self._count_pending_quality_posts(user_id, task)

                status.append(info)
        except Exception as e:
            self._log.error("Can`t get user tasks status %s. Info: %s", user_id, e)

        return status

    def get_task_title(self, task_type: int) -> str:
        task_titles = {
            TASK_DOWNLOAD: "Downloading posts from provider",
            TASK_MARK: 'Sync posts "read" state with provider',
            TASK_MARK_TELEGRAM: 'Sync posts "read" state with Telegram',
            TASK_GMAIL_SORT: "Sort Gmail emails by sender domain",
            TASK_TAGS: "Bulding posts tags",
            TASK_WORDS: "",
            TASK_LETTERS: "Buildings first letters dictionary",
            TASK_NER: "Named entity recognition",
            TASK_CLUSTERING: "Posts clusterization",
            TASK_W2V: "Learning Word2Vec (global only)",
            TASK_D2V: "Learning Doc2Vec",
            TASK_FASTTEXT: "Learning FastText (global only)",
            TASK_TAGS_SENTIMENT: "Tags sentiment",
            TASK_TAGS_GROUP: "Tags groups searching",
            TASK_TAGS_RANK: "Tags ranking",
            TASK_POST_GROUPING: "Post grouping (incremental, supports scope)",
            TASK_TAG_CLASSIFICATION: "Tags classification",
            TASK_POST_GROUPING_BATCH: "Post grouping (batch, incremental, supports scope)",
            TASK_TAG_CLASSIFICATION_BATCH: "Tags classification (batch)",
            TASK_DELETE_FEEDS: "Delete feeds",
            TASK_POST_GROUPING_CLEANUP: "Post grouping cleanup (supports scoped reprocess)",
            TASK_SNIPPET_CLUSTERING: "Snippet clustering",
            TASK_ANTHOLOGY: "Anthology generation (supports scoped reprocess)",
            TASK_SUMMARY_TREE: "Summary tree generation",
            TASK_FEED_REVIEW: "Feed comparison and queries",
            TASK_TOPIC_MERGE: "Topic merge (supports scoped reprocess)",
            TASK_RAW_DOWNLOAD: "Download raw provider data (incremental)",
            TASK_RAW_TO_POSTS: "Convert raw provider data to posts (incremental)",
            TASK_TAGS_TOPICS: "Find tags appearing in post topics",
            TASK_POST_QUALITY: "Post quality scoring (incremental, supports scope)",
            TASK_SOURCE_QUALITY: "Feed/category quality rollup (supports scope)",
            TASK_FEEDS_LIST: "Refresh sources list from provider (no posts)",
            TASK_TAGS_CORPUS_RANK: "Tags rank: sources, titles, trends",
            TASK_TAGS_COOC_RANK: "Tags rank: co-occurrence spread",
            TASK_TAGS_EMBED_RANK: "Tags rank: embeddings",
            TASK_TAGS_LLM_RANK: "Tags rank: LLM informativeness",
        }

        if task_type in task_titles:
            result = task_titles[task_type]
        else:
            result = ""
            self._log.error('Unknow task type "%s"', task_type)

        return result

    def _complete_user_task_if_done(self, owner: str, task_type: int) -> bool:
        user_task = self._db.tasks.find_one({"user": owner, "type": task_type})
        if task_type == TASK_POST_GROUPING:
            pending_count = self._count_pending_grouping_posts(owner, user_task or {})
        elif task_type == TASK_TAG_CLASSIFICATION:
            pending_count = self._db.tags.count_documents(
                {"owner": owner, "classifications": {"$exists": False}}
            )
        else:
            return False

        if pending_count > 0:
            return False

        if not user_task:
            return True

        self._db.tasks.delete_one({"_id": user_task["_id"]})
        return True

    def _find_external_user_task(self, owner: str) -> Optional[dict]:
        pipeline = [
            {
                "$match": {
                    "user": owner,
                    "type": {"$in": list(EXTERNAL_WORKER_ALLOWED_TASK_TYPES)},
                    "processing": {"$ne": TASK_FREEZED},
                }
            },
            {"$sample": {"size": 1}},
        ]
        candidates = list(self._db.tasks.aggregate(pipeline))
        if not candidates:
            return None
        return candidates[0]

    def _build_tag_classification_snippets(
        self, owner: str, tag: str, words: List[str]
    ) -> List[Dict[str, Any]]:
        snippets: List[Dict[str, Any]] = []
        max_posts = 2000
        max_snippets = 5000
        processed_posts = 0
        tag_words = set([tag] + words)

        cursor = self._db.posts.find(
            {"owner": owner, "tags": {"$all": [tag]}},
            projection={"lemmas": True, "pid": True},
        )

        for post in cursor:
            if processed_posts >= max_posts or len(snippets) >= max_snippets:
                break

            lemmas_data = post.get("lemmas")
            if not isinstance(lemmas_data, (bytes, bytearray)):
                continue

            try:
                lemmas_text = gzip.decompress(lemmas_data).decode("utf-8", "replace")
            except Exception:
                continue

            if not lemmas_text:
                continue

            words_list = lemmas_text.split()
            tag_indices = [i for i, word in enumerate(words_list) if word in tag_words]
            if not tag_indices:
                continue

            ranges = [(max(0, i - 20), min(len(words_list), i + 21)) for i in tag_indices]
            ranges.sort()

            merged_ranges: List[Tuple[int, int]] = []
            if ranges:
                curr_start, curr_end = ranges[0]
                for next_start, next_end in ranges[1:]:
                    if next_start <= curr_end:
                        curr_end = max(curr_end, next_end)
                    else:
                        merged_ranges.append((curr_start, curr_end))
                        curr_start, curr_end = next_start, next_end
                merged_ranges.append((curr_start, curr_end))

            for start, end in merged_ranges:
                if len(snippets) >= max_snippets:
                    break
                snippets.append(
                    {
                        "pid": post.get("pid"),
                        "snippet": " ".join(words_list[start:end]),
                    }
                )

            processed_posts += 1

        return snippets

    def claim_external_task(
        self, owner: str, worker_token_id: Optional[str] = None
    ) -> Optional[dict]:
        user_task = self._find_external_user_task(owner)
        if not user_task:
            return None

        task_type = user_task["type"]
        now_ts = time.time()
        claim_set: Dict[str, Any] = {"processing": now_ts}
        if worker_token_id:
            claim_set["external_claim_worker_token_id"] = worker_token_id
            claim_set["external_claimed_at"] = now_ts

        if task_type == TASK_POST_GROUPING:
            post = self._find_pending_grouping_post(
                owner,
                user_task,
                extra_query={"processing": claimable_item_processing()},
                claim_set=claim_set,
            )
            if not post:
                self._complete_user_task_if_done(owner, task_type)
                return None

            content = ""
            title = ""
            try:
                title = post.get("content", {}).get("title", "")
                raw_content = post.get("content", {}).get("content", b"")
                if isinstance(raw_content, (bytes, bytearray)):
                    content = gzip.decompress(raw_content).decode("utf-8", "replace")
                elif isinstance(raw_content, str):
                    content = raw_content
            except Exception:
                content = ""

            return {
                "task_id": str(user_task["_id"]),
                "task_type": task_type,
                "task_title": self.get_task_title(task_type),
                "item": {
                    "post_id": str(post["_id"]),
                    "pid": post.get("pid"),
                    "title": title,
                    "content": content,
                },
            }

        if task_type == TASK_TAG_CLASSIFICATION:
            tag = self._db.tags.find_one_and_update(
                {
                    "owner": owner,
                    "classifications": {"$exists": False},
                    "processing": claimable_item_processing(),
                },
                {"$set": claim_set},
            )
            if not tag:
                self._complete_user_task_if_done(owner, task_type)
                return None

            return {
                "task_id": str(user_task["_id"]),
                "task_type": task_type,
                "task_title": self.get_task_title(task_type),
                "item": {
                    "tag_id": str(tag["_id"]),
                    "tag": tag.get("tag", ""),
                    "words": tag.get("words", []),
                    "snippets": self._build_tag_classification_snippets(
                        owner,
                        tag.get("tag", ""),
                        tag.get("words", []),
                    ),
                },
            }

        return None

    def submit_external_task_result(
        self,
        owner: str,
        task_type: int,
        item_id: str,
        success: bool,
        result: Optional[Dict[str, Any]] = None,
        error: str = "",
        worker_token_id: Optional[str] = None,
    ) -> bool:
        if task_type not in EXTERNAL_WORKER_ALLOWED_TASK_TYPES:
            return False

        if not item_id:
            return False

        if result is None:
            result = {}

        try:
            item_object_id = ObjectId(item_id)
        except Exception:
            return False

        submit_ts = time.time()
        submit_audit_set: Dict[str, Any] = {"external_submitted_at": submit_ts}
        if worker_token_id:
            submit_audit_set["external_result_worker_token_id"] = worker_token_id

        if task_type == TASK_POST_GROUPING:
            submit_filter: Dict[str, Any] = {
                "_id": item_object_id,
                "owner": owner,
                "grouping": {"$exists": False},
                "processing": {"$ne": POST_NOT_IN_PROCESSING},
            }
            if worker_token_id:
                submit_filter["external_claim_worker_token_id"] = worker_token_id
            post = self._db.posts.find_one_and_update(
                submit_filter,
                {"$set": {"processing": submit_ts}},
                return_document=ReturnDocument.BEFORE,
            )
            if not post:
                return False

            if success:
                sentences = result.get("sentences")
                groups = result.get("groups")
                if not isinstance(sentences, list) or not isinstance(groups, dict):
                    self._db.posts.update_one(
                        {
                            "_id": item_object_id,
                            "owner": owner,
                            "processing": submit_ts,
                        },
                        {
                            "$set": {
                                "processing": POST_NOT_IN_PROCESSING,
                                "external_error": "Invalid result format",
                                **submit_audit_set,
                            },
                            "$unset": {
                                "external_claim_worker_token_id": "",
                                "external_claimed_at": "",
                            },
                        },
                    )
                    return False

                post_pid = post.get("pid")
                if post_pid is None:
                    self._db.posts.update_one(
                        {
                            "_id": item_object_id,
                            "owner": owner,
                            "processing": submit_ts,
                        },
                        {
                            "$set": {
                                "processing": POST_NOT_IN_PROCESSING,
                                "external_error": "Missing post pid",
                                **submit_audit_set,
                            },
                            "$unset": {
                                "external_claim_worker_token_id": "",
                                "external_claimed_at": "",
                            },
                        },
                    )
                    return False

                post_grouping = RssTagPostGrouping(self._db)
                saved = post_grouping.save_grouped_posts(
                    owner,
                    [str(post_pid)],
                    sentences,
                    groups,
                )
                if not saved:
                    self._db.posts.update_one(
                        {
                            "_id": item_object_id,
                            "owner": owner,
                            "processing": submit_ts,
                        },
                        {
                            "$set": {
                                "processing": POST_NOT_IN_PROCESSING,
                                "external_error": "Failed to save grouping",
                                **submit_audit_set,
                            },
                            "$unset": {
                                "external_claim_worker_token_id": "",
                                "external_claimed_at": "",
                            },
                        },
                    )
                    return False

                self._db.posts.update_one(
                    {
                        "_id": item_object_id,
                        "owner": owner,
                        "processing": submit_ts,
                    },
                    {
                        "$set": {
                            "processing": POST_NOT_IN_PROCESSING,
                            "grouping": 1,
                            **submit_audit_set,
                        },
                        "$unset": {
                            "external_claim_worker_token_id": "",
                            "external_claimed_at": "",
                        },
                    },
                )
                self._complete_user_task_if_done(owner, task_type)
                return True

            self._db.posts.update_one(
                {
                    "_id": item_object_id,
                    "owner": owner,
                    "grouping": {"$exists": False},
                    "processing": submit_ts,
                },
                {
                    "$set": {
                        "processing": POST_NOT_IN_PROCESSING,
                        "external_error": error[:MAX_EXTERNAL_ERROR_LENGTH],
                        **submit_audit_set,
                    },
                    "$unset": {
                        "external_claim_worker_token_id": "",
                        "external_claimed_at": "",
                    },
                },
            )
            return True

        if task_type == TASK_TAG_CLASSIFICATION:
            submit_filter = {
                "_id": item_object_id,
                "owner": owner,
                "classifications": {"$exists": False},
                "processing": {"$ne": TAG_NOT_IN_PROCESSING},
            }
            if worker_token_id:
                submit_filter["external_claim_worker_token_id"] = worker_token_id
            tag = self._db.tags.find_one_and_update(
                submit_filter,
                {"$set": {"processing": submit_ts}},
                return_document=ReturnDocument.BEFORE,
            )
            if not tag:
                return False

            if success:
                classifications = result.get("classifications", [])
                if not isinstance(classifications, list):
                    self._db.tags.update_one(
                        {
                            "_id": item_object_id,
                            "owner": owner,
                            "processing": submit_ts,
                        },
                        {
                            "$set": {
                                "processing": TAG_NOT_IN_PROCESSING,
                                "external_error": "Invalid classifications format",
                                **submit_audit_set,
                            },
                            "$unset": {
                                "external_claim_worker_token_id": "",
                                "external_claimed_at": "",
                            },
                        },
                    )
                    return False

                tags_h = RssTagTags(self._db)
                tags_h.add_classifications(owner, tag.get("tag", ""), classifications)
                self._db.tags.update_one(
                    {
                        "_id": item_object_id,
                        "owner": owner,
                        "processing": submit_ts,
                    },
                    {
                        "$set": {
                            "processing": TAG_NOT_IN_PROCESSING,
                            **submit_audit_set,
                        },
                        "$unset": {
                            "external_claim_worker_token_id": "",
                            "external_claimed_at": "",
                        },
                    },
                )
                self._complete_user_task_if_done(owner, task_type)
                return True

            self._db.tags.update_one(
                {
                    "_id": item_object_id,
                    "owner": owner,
                    "classifications": {"$exists": False},
                    "processing": submit_ts,
                },
                {
                    "$set": {
                        "processing": TAG_NOT_IN_PROCESSING,
                        "external_error": error[:MAX_EXTERNAL_ERROR_LENGTH],
                        **submit_audit_set,
                    },
                    "$unset": {
                        "external_claim_worker_token_id": "",
                        "external_claimed_at": "",
                    },
                },
            )
            return True

        return False

    def freeze_tasks(
        self, user: dict, type: int, provider: Optional[str] = None
    ) -> Optional[bool]:
        """Pause a user's tasks (all types when ``type == TASK_ALL``).

        ``provider`` restricts the pause to that provider's tasks.

        Delegates to the state machine, which marks matching non-dead docs
        ``paused`` and dual-writes ``processing = TASK_FREEZED``.
        """
        try:
            self._state.pause(
                user["sid"], None if type == TASK_ALL else type, provider
            )
            result = True
        except Exception as e:
            result = None
            self._log.error(
                "Can`t freeze tasks? user %s, type %s. Info: %s", user["sid"], type, e
            )

        return result

    def unfreeze_tasks(self, user: dict, type: int) -> Optional[bool]:
        """Resume a user's paused/dead tasks (all types when ``type == TASK_ALL``).

        Deliberate behavior change: resume only touches ``paused``/``dead`` docs
        and never running ones. Stuck claims are no longer force-reset here; they
        self-heal via lease expiry in ``TaskStateMachine.claim``.
        """
        try:
            self._state.resume(user["sid"], None if type == TASK_ALL else type)
            result = True
        except Exception as e:
            result = None
            self._log.error(
                "Can`t unfreeze tasks? user %s, type %s. Info: %s", user["sid"], type, e
            )

        return result
