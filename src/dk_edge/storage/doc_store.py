"""MongoDB DocStore + an in-memory variant for tests / infra-free smoke runs.

Select with DK_EDGE_STORE=memory (in-memory) or default (mongo). Writes are
upserts keyed by idempotency fields (rule #1); batch writes use bulk_write
(rule #2 scalability)."""

from __future__ import annotations

import copy
from typing import Any

from ..config import Config
from .base import DocStore


class MongoDocStore(DocStore):
    # collections that are MongoDB time-series
    _TS = {"odds_ts"}

    def __init__(self, cfg: Config):
        from pymongo import MongoClient
        self._client = MongoClient(cfg.mongo_uri)
        self._db = self._client[cfg.mongo_db]
        self._ensure()

    def _ensure(self) -> None:
        existing = set(self._db.list_collection_names())
        if "odds_ts" not in existing:
            self._db.create_collection(
                "odds_ts",
                timeseries={"timeField": "ts_dt", "metaField": "line_id", "granularity": "seconds"},
            )
        self._db.tickets.create_index("idempotency_key", unique=True)
        self._db.settlements.create_index("ticket_id", unique=True)
        self._db.events.create_index("event_id", unique=True)
        self._db.metrics.create_index("cycle")
        self._db.model_registry.create_index([("kind", 1), ("status", 1)])

    def upsert(self, collection, key, doc):
        self._db[collection].update_one(key, {"$set": doc}, upsert=True)

    def bulk_upsert(self, collection, key_field, docs):
        from pymongo import UpdateOne
        if not docs:
            return 0
        ops = [UpdateOne({key_field: d[key_field]}, {"$set": d}, upsert=True) for d in docs]
        res = self._db[collection].bulk_write(ops, ordered=False)
        return (res.upserted_count or 0) + (res.modified_count or 0)

    def append_ts(self, collection, doc):
        import datetime
        d = dict(doc)
        d["ts_dt"] = datetime.datetime.utcfromtimestamp(d.get("ts", 0.0))
        self._db[collection].insert_one(d)

    def find(self, collection, query, sort=None, limit=0):
        cur = self._db[collection].find(query, {"_id": 0})
        if sort:
            cur = cur.sort(sort)
        if limit:
            cur = cur.limit(limit)
        return list(cur)

    def find_one(self, collection, query):
        return self._db[collection].find_one(query, {"_id": 0})


class MemoryDocStore(DocStore):
    """Dict-backed store with identical semantics — for tests / infra-free runs."""

    def __init__(self, cfg: Config | None = None):
        self._c: dict[str, list[dict[str, Any]]] = {}

    def _col(self, name):
        return self._c.setdefault(name, [])

    def upsert(self, collection, key, doc):
        col = self._col(collection)
        for i, d in enumerate(col):
            if all(d.get(k) == v for k, v in key.items()):
                col[i] = {**d, **doc}
                return
        col.append({**key, **doc})

    def bulk_upsert(self, collection, key_field, docs):
        for d in docs:
            self.upsert(collection, {key_field: d[key_field]}, d)
        return len(docs)

    def append_ts(self, collection, doc):
        self._col(collection).append(copy.deepcopy(doc))

    def find(self, collection, query, sort=None, limit=0):
        res = [copy.deepcopy(d) for d in self._col(collection)
               if all(d.get(k) == v for k, v in query.items())]
        for field, direction in reversed(sort or []):
            res.sort(key=lambda d: d.get(field, 0), reverse=(direction < 0))
        return res[:limit] if limit else res

    def find_one(self, collection, query):
        r = self.find(collection, query, limit=1)
        return r[0] if r else None
