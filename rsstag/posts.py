import logging
from typing import Optional, List, Iterator, Tuple
import gzip

from pymongo import MongoClient, DESCENDING, ASCENDING, UpdateMany


class RssTagPosts:
    indexes = ["owner", "category_id", "feed_id", "read", "tags", "pid", "processing"]
    # Pending-work claims filter on a missing marker (``grouping``/``quality``
    # ``$exists: False``). Without the marker in the index Mongo walks and
    # fetches every post of the owner on each claim; with it the scan is
    # bounded to ``marker: null`` keys, i.e. only the still-pending posts.
    compound_indexes: List[List[Tuple[str, int]]] = [
        [("owner", ASCENDING), ("grouping", ASCENDING), ("processing", ASCENDING)],
        [("owner", ASCENDING), ("quality", ASCENDING), ("processing", ASCENDING)],
    ]

    def __init__(self, db: MongoClient) -> None:
        self._db: MongoClient = db
        self._log = logging.getLogger("posts")

    def prepare(self) -> None:
        for index in self.indexes:
            try:
                self._db.posts.create_index(index)
            except Exception as e:
                self._log.warning(
                    "Can`t create index %s. May be already exists. Info: %s", index, e
                )
        for compound in self.compound_indexes:
            try:
                self._db.posts.create_index(compound)
            except Exception as e:
                self._log.warning(
                    "Can`t create index %s. May be already exists. Info: %s", compound, e
                )

    def get_by_category(
        self,
        owner: str,
        only_unread: Optional[bool] = None,
        category: str = "",
        projection: Optional[dict] = None,
        context_tags: Optional[list] = None,
    ) -> Iterator[dict]:
        query = {"owner": owner}
        if category:
            query["category_id"] = category

        if only_unread is not None:
            query["read"] = not only_unread
        if context_tags:
            query["tags"] = {"$all": context_tags}
        if only_unread is not None:
            sort = [("feed_id", DESCENDING), ("unix_date", DESCENDING)]
        else:
            sort = [("unix_date", DESCENDING)]

        return (
            self._db.posts.find(query, projection=projection)
            .allow_disk_use(True)
            .sort(sort)
        )

    def get_all(
        self,
        owner: str,
        only_unread: Optional[bool] = None,
        projection: Optional[dict] = None,
    ) -> Iterator[dict]:
        query = {"owner": owner}
        if only_unread is not None:
            query["read"] = not only_unread

        return self._db.posts.find(query, projection=projection)

    def get_grouped_stat(
        self, owner: str, only_unread: Optional[bool] = None
    ) -> Iterator[dict]:
        query = {"owner": owner}
        if only_unread is not None:
            query["read"] = not only_unread

        return self._db.posts.aggregate(
            [
                {"$match": query},
                {
                    "$group": {
                        "_id": "$feed_id",
                        "category_id": {"$first": "$category_id"},
                        "count": {"$sum": 1},
                    }
                },
            ]
        )

    def get_grouped_read_stat(self, owner: str) -> Iterator[dict]:
        """Per-feed counts of read and unread posts, regardless of user filters."""
        return self._db.posts.aggregate(
            [
                {"$match": {"owner": owner}},
                {
                    "$group": {
                        "_id": "$feed_id",
                        "category_id": {"$first": "$category_id"},
                        "read": {"$sum": {"$cond": [{"$eq": ["$read", True]}, 1, 0]}},
                        "unread": {"$sum": {"$cond": [{"$eq": ["$read", True]}, 0, 1]}},
                    }
                },
            ]
        )

    def get_by_tags(
        self,
        owner: str,
        tags: list,
        only_unread: Optional[bool] = None,
        projection: Optional[dict] = None,
        context_tags: Optional[list] = None,
        feed_id: Optional[str] = None,
    ) -> Iterator[dict]:
        """
        Get posts matching tags.

        Args:
            context_tags: Additional tags to require (from context filter).
                         These are merged with `tags` using AND logic.

        TODO: may be need change condition from 'tags': {'$all': tags} to 'tags': {'$elemMAtch': {'$in': tags}}
        """
        # Combine main tags with context tags
        all_tags = list(tags)
        if context_tags:
            for ct in context_tags:
                if ct not in all_tags:
                    all_tags.append(ct)

        query = {"owner": owner, "tags": {"$all": all_tags}}
        if feed_id is not None:
            query["feed_id"] = feed_id
        if only_unread is not None:
            query["read"] = not only_unread
        sort_data = [("feed_id", DESCENDING), ("unix_date", DESCENDING)]

        return (
            self._db.posts.find(query, projection=projection)
            .allow_disk_use(True)
            .sort(sort_data)
        )

    def get_tag_feed_counts(
        self,
        owner: str,
        tag: str,
        only_unread: Optional[bool] = None,
        context_tags: Optional[list[str]] = None,
    ) -> Iterator[dict]:
        """Count matching posts per feed without fetching post content."""
        tags: list[str] = list(dict.fromkeys([tag] + list(context_tags or [])))
        query: dict = {"owner": owner, "tags": {"$all": tags}}
        if only_unread is not None:
            query["read"] = not only_unread
        return self._db.posts.aggregate(
            [
                {"$match": query},
                {"$group": {"_id": "$feed_id", "count": {"$sum": 1}}},
            ]
        )

    def get_recent_by_tags(
        self,
        owner: str,
        tags: List[str],
        limit: int,
        only_unread: Optional[bool] = None,
        projection: Optional[dict] = None,
        context_tags: Optional[List[str]] = None,
    ) -> Iterator[dict]:
        """Get the newest posts matching all tags, capped for aggregate views."""
        all_tags: List[str] = list(dict.fromkeys(list(tags) + list(context_tags or [])))
        query: dict = {"owner": owner, "tags": {"$all": all_tags}}
        if only_unread is not None:
            query["read"] = not only_unread
        return (
            self._db.posts.find(query, projection=projection)
            .sort([("unix_date", DESCENDING)])
            .limit(limit)
        )

    def count_by_tags(self, owner: str, tags: List[str], only_unread: Optional[bool] = None) -> int:
        query: dict = {"owner": owner, "tags": {"$all": tags}}
        if only_unread is not None:
            query["read"] = not only_unread
        return self._db.posts.count_documents(query)

    @staticmethod
    def tags_filter_query(
        owner: str,
        tags: List[str],
        match_all: bool,
        read: Optional[bool] = None,
        categories: Optional[List[str]] = None,
        feeds: Optional[List[str]] = None,
    ) -> dict:
        """Owner's posts with all (``match_all``) or any of ``tags``, from any selected source.

        Sources are the union of ``categories`` and ``feeds``; none selected means all sources.
        No tags means tags are not filtered.
        """
        query: dict = {"owner": owner}
        if tags:
            query["tags"] = {"$all" if match_all else "$in": list(tags)}
        query.update(RssTagPosts.sources_query(categories, feeds))
        if read is not None:
            query["read"] = read
        return query

    @staticmethod
    def sources_query(
        categories: Optional[List[str]], feeds: Optional[List[str]]
    ) -> dict:
        """Posts in any of ``categories`` or from any of ``feeds``; empty when neither is set."""
        parts: List[dict] = []
        if categories:
            parts.append({"category_id": {"$in": list(categories)}})
        if feeds:
            parts.append({"feed_id": {"$in": list(feeds)}})
        if len(parts) > 1:
            return {"$or": parts}
        return parts[0] if parts else {}

    def find_by_tags_filter(
        self,
        owner: str,
        tags: List[str],
        match_all: bool,
        read: Optional[bool] = None,
        projection: Optional[dict] = None,
        limit: int = 0,
        categories: Optional[List[str]] = None,
        feeds: Optional[List[str]] = None,
    ) -> Iterator[dict]:
        query: dict = self.tags_filter_query(
            owner, tags, match_all, read, categories, feeds
        )
        return (
            self._db.posts.find(query, projection=projection)
            .sort([("unix_date", DESCENDING)])
            .limit(limit)
        )

    def count_by_tags_filter(
        self,
        owner: str,
        tags: List[str],
        match_all: bool,
        read: Optional[bool] = None,
        categories: Optional[List[str]] = None,
        feeds: Optional[List[str]] = None,
    ) -> int:
        return self._db.posts.count_documents(
            self.tags_filter_query(owner, tags, match_all, read, categories, feeds)
        )

    def get_by_feed_id(
        self,
        owner: str,
        feed_id: str,
        only_unread: Optional[bool] = None,
        projection: Optional[dict] = None,
        context_tags: Optional[list] = None,
    ) -> Iterator[dict]:
        query = {"owner": owner, "feed_id": feed_id}
        if only_unread is not None:
            query["read"] = not only_unread
        if context_tags:
            query["tags"] = {"$all": context_tags}
        if only_unread is not None:
            sort = [("feed_id", DESCENDING), ("unix_date", DESCENDING)]
        else:
            sort = [("unix_date", DESCENDING)]

        return (
            self._db.posts.find(query, projection=projection)
            .allow_disk_use(True)
            .sort(sort)
        )

    def get_by_pid(
        self, owner: str, pid: str | int, projection: Optional[dict] = None
    ) -> Optional[dict]:
        query = {"owner": owner, "pid": pid}

        return self._db.posts.find_one(query, projection=projection)

    def get_by_id(
        self, owner: str, pid: str, projection: Optional[dict] = None
    ) -> Optional[dict]:
        query = {"owner": owner, "id": pid}

        return self._db.posts.find_one(query, projection=projection)

    def get_by_pids(
        self, owner: str, pids: List[str | int], projection: Optional[dict] = None
    ) -> Iterator[dict]:
        query = {"owner": owner, "pid": {"$in": pids}}

        return self._db.posts.find(query, projection=projection)

    def get_by_tags_list(self, owner: str, tags: list, only_unread: Optional[bool] = None, projection: Optional[dict] = None) -> Iterator[dict]:
        query = {"owner": owner, "tags": {"$in": tags}}
        if only_unread is not None:
            query["read"] = not only_unread
        return self._db.posts.find(query, projection=projection)

    def get_by_query(self, query: dict, projection: Optional[dict] = None) -> Iterator[dict]:
        return self._db.posts.find(query, projection=projection)

    def get_processing(self, owner: str) -> Iterator[dict]:
        query = {"owner": owner, "processing": {"$ne": 0, "$exists": True}}
        return self._db.posts.find(query, projection={"pid": True, "title": True, "processing": True})

    def reset_processing(self, owner: str, pid: str) -> None:
        self._db.posts.update_one({"owner": owner, "pid": pid}, {"$set": {"processing": 0}})

    def change_status(self, owner: str, pids: List[str | int], readed: bool) -> bool:
        query = {"owner": owner, "pid": {"$in": pids}}
        self._db.posts.update_many(query, {"$set": {"read": readed}})

        return True

    def get_stat(self, owner: str) -> dict:
        result = {"unread": 0, "read": 0, "tags": 0}
        cursor = self._db.posts.aggregate(
            [
                {"$match": {"owner": owner}},
                {"$group": {"_id": "$read", "counter": {"$sum": 1}}},
            ]
        )
        for dt in cursor:
            if dt["_id"]:
                result["read"] = dt["counter"]
            else:
                result["unread"] = dt["counter"]
        result["tags"] = self._db.tags.count_documents({"owner": owner})

        return result

    def set_clusters(self, owner: str, similars: dict) -> bool:
        updates = [
            UpdateMany(
                {"owner": owner, "pid": {"$in": list(ids)}},
                {"$addToSet": {"clusters": cluster}},
            )
            for cluster, ids in similars.items()
        ]

        if updates:
            self._db.posts.bulk_write(updates)

        return True

    def get_neighbors_by_unix_date(
        self,
        owner: str,
        unix_date: float,
        count: int,
        projection: Optional[dict] = None,
    ) -> List[dict]:
        before = list(
            self._db.posts.find(
                {"owner": owner, "unix_date": {"$lt": unix_date}},
                projection=projection,
            )
            .sort("unix_date", DESCENDING)
            .limit(count)
        )
        after = list(
            self._db.posts.find(
                {"owner": owner, "unix_date": {"$gt": unix_date}},
                projection=projection,
            )
            .sort("unix_date", ASCENDING)
            .limit(count)
        )
        return before + after

    def get_by_clusters(
        self,
        owner: str,
        clusters: list,
        only_unread: Optional[bool] = None,
        projection: Optional[dict] = None,
        context_tags: Optional[list] = None,
    ) -> Iterator[dict]:
        query = {
            "owner": owner,
            "clusters": {"$exists": True, "$elemMatch": {"$in": clusters}},
        }
        if only_unread is not None:
            query["read"] = not only_unread
        if context_tags:
            query["tags"] = {"$all": context_tags}
        sort_data = [("feed_id", DESCENDING), ("unix_date", DESCENDING)]

        return (
            self._db.posts.find(query, projection=projection)
            .allow_disk_use(True)
            .sort(sort_data)
        )

    def get_clusters(self, posts: List[dict]) -> set:
        result = set()
        field = "clusters"
        for post in posts:
            if (field in post) and post[field]:
                result.update(post[field])

        return result

    def count(self, owner: str) -> int:
        return self._db.posts.count_documents({"owner": owner})


class PostLemmaSentence:
    def __init__(self, db: MongoClient, owner: str, split: bool = False):
        self.__db = db
        self.__owner = owner
        self.__split = split

    def __iter__(self):
        cursor = self.__db.posts.find(
            {"owner": self.__owner}, projection={"lemmas": True}
        )
        if self.__split:
            for p in cursor:
                yield gzip.decompress(p["lemmas"]).decode("utf-8", "replace").split()
        else:
            for p in cursor:
                yield gzip.decompress(p["lemmas"]).decode("utf-8", "replace")

    def count(self) -> int:
        return self.__db.posts.count_documents({"owner": self.__owner})
