"""Feed review persistence (``feed_reviews`` collection).

A review is one comparison, question or ranking over feeds and categories. The
worker in ``rsstag.feed_review`` fills ``steps``, ``progress`` and ``result``;
writes are fenced by ``run_id`` so a deleted or restarted run can't be revived.
"""

import logging
import time
import uuid
from typing import Any, Dict, List, Optional

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import DESCENDING, ReturnDocument
from pymongo.database import Database

COLLECTION: str = "feed_reviews"
STATUS_PENDING: str = "pending"
STATUS_PROCESSING: str = "processing"
STATUS_DONE: str = "done"
STATUS_FAILED: str = "failed"
PROCESSING_TIMEOUT_SECONDS: float = 3600.0
LIST_LIMIT: int = 50


def is_stuck(doc: Dict[str, Any]) -> bool:
    return (
        doc.get("status") == STATUS_PROCESSING
        and float(doc.get("updated_at") or 0) <= time.time() - PROCESSING_TIMEOUT_SECONDS
    )


def _reset_fields() -> Dict[str, Any]:
    return {"progress": {"done": 0, "total": 0}, "steps": [], "error": None, "result": None}


class RssTagFeedReviews:
    def __init__(self, db: Database) -> None:
        self._db: Database = db
        self._log: logging.Logger = logging.getLogger("feed_reviews")

    @property
    def _coll(self) -> Any:
        return self._db[COLLECTION]

    def prepare(self) -> None:
        try:
            self._coll.create_index([("owner", 1), ("status", 1)])
            self._coll.create_index([("owner", 1), ("created_at", -1)])
        except Exception as exc:
            self._log.warning("Can't create feed review indexes: %s", exc)

    def create(self, owner: str, kind: str, params: Dict[str, Any]) -> Optional[str]:
        now: float = time.time()
        try:
            return str(self._coll.insert_one({
                "owner": owner, "kind": kind, "params": params, "status": STATUS_PENDING,
                **_reset_fields(), "created_at": now, "updated_at": now,
            }).inserted_id)
        except Exception as exc:
            self._log.error("Can't create feed review for %s: %s", owner, exc)
            return None

    def get_by_id(self, owner: str, review_id: Any) -> Optional[Dict[str, Any]]:
        object_id: Optional[ObjectId] = _to_object_id(review_id)
        if object_id is None:
            return None
        return self._coll.find_one({"_id": object_id, "owner": owner})

    def list_by_owner(self, owner: str) -> List[Dict[str, Any]]:
        return list(
            self._coll.find({"owner": owner}, projection={"result": 0, "steps": 0})
            .sort("created_at", DESCENDING).limit(LIST_LIMIT)
        )

    def count_pending(self, owner: str) -> int:
        return self._coll.count_documents({"owner": owner, "status": STATUS_PENDING})

    def claim_next(self, owner: str) -> Optional[Dict[str, Any]]:
        """Atomically claim the oldest pending review of an owner."""
        return self._coll.find_one_and_update(
            {"owner": owner, "status": STATUS_PENDING},
            {"$set": {"status": STATUS_PROCESSING, "run_id": uuid.uuid4().hex,
                      "updated_at": time.time(), **_reset_fields()}},
            sort=[("created_at", 1)],
            return_document=ReturnDocument.AFTER,
        )

    def set_progress(self, review_id: Any, owner: str, run_id: str, done: int, total: int) -> bool:
        return self._update(review_id, owner, run_id, {"progress": {"done": done, "total": total}})

    def add_step(self, review_id: Any, owner: str, run_id: str, step: Dict[str, Any]) -> bool:
        return self._update(review_id, owner, run_id, {}, push={"steps": step})

    def save_result(self, review_id: Any, owner: str, run_id: str, result: Dict[str, Any]) -> bool:
        return self._update(
            review_id, owner, run_id, {"result": result, "status": STATUS_DONE, "error": None})

    def fail(self, review_id: Any, owner: str, run_id: str, message: str) -> bool:
        return self._update(
            review_id, owner, run_id, {"status": STATUS_FAILED, "error": message[:500]})

    def reset_for_retry(self, owner: str, review_id: Any) -> bool:
        """Queue the review again unless a live run still holds it."""
        object_id: Optional[ObjectId] = _to_object_id(review_id)
        if object_id is None:
            return False
        now: float = time.time()
        result: Any = self._coll.update_one(
            {"_id": object_id, "owner": owner, "$or": [
                {"status": {"$ne": STATUS_PROCESSING}},
                {"updated_at": {"$lte": now - PROCESSING_TIMEOUT_SECONDS}},
            ]},
            {"$set": {"status": STATUS_PENDING, "updated_at": now, **_reset_fields()},
             "$unset": {"run_id": ""}},
        )
        return result.matched_count > 0

    def delete(self, owner: str, review_id: Any) -> bool:
        object_id: Optional[ObjectId] = _to_object_id(review_id)
        if object_id is None:
            return False
        return self._coll.delete_one({"_id": object_id, "owner": owner}).deleted_count > 0

    def _update(
        self, review_id: Any, owner: str, run_id: str, fields: Dict[str, Any],
        push: Optional[Dict[str, Any]] = None,
    ) -> bool:
        update: Dict[str, Any] = {"$set": {**fields, "updated_at": time.time()}}
        if push:
            update["$push"] = push
        return self._coll.update_one(
            {"_id": _to_object_id(review_id), "owner": owner,
             "status": STATUS_PROCESSING, "run_id": run_id},
            update,
        ).matched_count > 0


def _to_object_id(value: Any) -> Optional[ObjectId]:
    try:
        return ObjectId(str(value))
    except (InvalidId, TypeError):
        return None
