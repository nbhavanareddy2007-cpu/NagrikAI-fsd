from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.config import get_settings

logger = logging.getLogger("nagrikai.database")

_lock = threading.RLock()
_mongo_client: Optional[MongoClient] = None
_mongo_db: Optional[Database] = None
_database_mode: str = "local_dev_store"

_LOCAL_STORE_DIR = Path(__file__).resolve().parent.parent / "nagrikai_dev_store"
_LOCAL_STORE_FILE = _LOCAL_STORE_DIR / "store.json"


def _load_json_dataset(filename: str) -> List[Dict[str, Any]]:
    file_path = get_settings().data_dir / filename
    if not file_path.exists():
        return []
    return json.loads(file_path.read_text(encoding="utf-8"))


def _read_local_store() -> Dict[str, List[Dict[str, Any]]]:
    with _lock:
        _LOCAL_STORE_DIR.mkdir(parents=True, exist_ok=True)
        if not _LOCAL_STORE_FILE.exists():
            initial = {
                "users": [],
                "email_verifications": [],
                "document_analyses": [],
                "reminders": [],
                "notification_logs": [],
                "notifications": [],
                "official_sources": _load_json_dataset("official_sources.json"),
                "government_schemes": _load_json_dataset("government_schemes.json"),
            }
            _LOCAL_STORE_FILE.write_text(json.dumps(initial, indent=2), encoding="utf-8")
            return initial

        parsed = json.loads(_LOCAL_STORE_FILE.read_text(encoding="utf-8"))
        return {
            "users": parsed.get("users") or [],
            "email_verifications": parsed.get("email_verifications") or [],
            "document_analyses": parsed.get("document_analyses") or [],
            "reminders": parsed.get("reminders") or [],
            "notification_logs": parsed.get("notification_logs") or [],
            "notifications": parsed.get("notifications") or [],
            "official_sources": parsed.get("official_sources")
            or _load_json_dataset("official_sources.json"),
            "government_schemes": parsed.get("government_schemes")
            or _load_json_dataset("government_schemes.json"),
        }


def _write_local_store(data: Dict[str, List[Dict[str, Any]]]) -> None:
    with _lock:
        _LOCAL_STORE_DIR.mkdir(parents=True, exist_ok=True)
        # Write then rename, so a crash mid-write can't leave a half-written store.
        tmp_file = _LOCAL_STORE_FILE.with_suffix(".tmp")
        tmp_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp_file, _LOCAL_STORE_FILE)


def init_database() -> None:
    """
    Connect to MongoDB Atlas development database (`nagrikai_dev` by default),
    create collection indexes (preserving `email_verifications` intact),
    and seed verified government datasets if collections are empty.
    """
    global _mongo_client, _mongo_db, _database_mode
    settings = get_settings()
    uri = settings.mongodb_uri.strip()
    db_name = settings.mongodb_db_name.strip() or "nagrikai_dev"

    if uri and "<username>" not in uri and "<cluster>" not in uri:
        try:
            client = MongoClient(uri, serverSelectionTimeoutMS=5000)
            client.admin.command("ping")
            db_conn = client[db_name]

            # Preserve all 7 collections including email_verifications
            db_conn["users"].create_index([("email", ASCENDING)], unique=True)
            db_conn["users"].create_index([("id", ASCENDING)], unique=True)
            db_conn["email_verifications"].create_index(
                [("email", ASCENDING), ("purpose", ASCENDING)]
            )
            db_conn["document_analyses"].create_index(
                [("user_id", ASCENDING), ("created_at", DESCENDING)]
            )
            db_conn["document_analyses"].create_index(
                [("analysis_id", ASCENDING)], unique=True
            )
            db_conn["reminders"].create_index(
                [("user_id", ASCENDING), ("remind_at", ASCENDING)]
            )
            db_conn["notification_logs"].create_index(
                [("reminder_id", ASCENDING), ("scheduled_for", ASCENDING)], unique=True
            )
            db_conn["notifications"].create_index(
                [
                    ("user_id", ASCENDING),
                    ("reminder_id", ASCENDING),
                    ("scheduled_for", ASCENDING),
                ],
                unique=True,
            )
            db_conn["official_sources"].create_index([("id", ASCENDING)], unique=True)
            db_conn["government_schemes"].create_index([("id", ASCENDING)], unique=True)

            if db_conn["official_sources"].count_documents({}) == 0:
                sources = _load_json_dataset("official_sources.json")
                if sources:
                    db_conn["official_sources"].insert_many(sources)

            if db_conn["government_schemes"].count_documents({}) == 0:
                schemes = _load_json_dataset("government_schemes.json")
                if schemes:
                    db_conn["government_schemes"].insert_many(schemes)

            _mongo_client = client
            _mongo_db = db_conn
            _database_mode = "mongodb_atlas"
            logger.info("Connected to MongoDB Atlas database '%s'.", db_name)
            return
        except PyMongoError as exc:
            if settings.is_production:
                raise RuntimeError(
                    "MongoDB connection failed in production; refusing to start "
                    "on the local dev store, which would lose data."
                ) from exc
            logger.warning(
                "MongoDB Atlas connection failed (%s); falling back to local dev store.",
                exc,
            )
            _mongo_client = None
            _mongo_db = None
    elif settings.is_production:
        raise RuntimeError("MONGODB_URI must be set when APP_ENV=production.")

    # shortcut: the JSON store is single-process only; fine for local dev, never for production.
    _database_mode = "local_dev_store"
    _read_local_store()
    logger.info(
        "MONGODB_URI not configured; using isolated local dev store (nagrikai_dev_store/)."
    )


def close_database() -> None:
    global _mongo_client, _mongo_db
    if _mongo_client is not None:
        _mongo_client.close()
        _mongo_client = None
        _mongo_db = None


def get_database_mode() -> str:
    return _database_mode


def get_database_name() -> str:
    settings = get_settings()
    return settings.mongodb_db_name.strip() or "nagrikai_dev"


class _UsersRepo:
    def find_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        normalized = email.strip().lower()
        if _mongo_db is not None:
            return _mongo_db["users"].find_one({"email": normalized}, {"_id": 0})
        store = _read_local_store()
        return next((u for u in store["users"] if u.get("email") == normalized), None)

    def find_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        if _mongo_db is not None:
            return _mongo_db["users"].find_one({"id": user_id}, {"_id": 0})
        store = _read_local_store()
        return next((u for u in store["users"] if u.get("id") == user_id), None)

    def insert(self, user: Dict[str, Any]) -> None:
        if _mongo_db is not None:
            _mongo_db["users"].insert_one(dict(user))
            return
        with _lock:
            store = _read_local_store()
            if any(u.get("email") == user.get("email") for u in store["users"]):
                raise ValueError("Duplicate email")
            store["users"].append(dict(user))
            _write_local_store(store)

    def update_by_id(self, user_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if _mongo_db is not None:
            _mongo_db["users"].update_one({"id": user_id}, {"$set": patch})
            return self.find_by_id(user_id)
        with _lock:
            store = _read_local_store()
            for idx, u in enumerate(store["users"]):
                if u.get("id") == user_id:
                    store["users"][idx] = {**u, **patch}
                    _write_local_store(store)
                    return store["users"][idx]
        return None

    def add_push_subscription(
        self, user_id: str, subscription: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        if _mongo_db is not None:
            updated = _mongo_db["users"].update_one(
                {
                    "id": user_id,
                    "push_subscriptions.endpoint": subscription.get("endpoint"),
                },
                {"$set": {"push_subscriptions.$": dict(subscription)}},
            )
            if not updated.matched_count:
                _mongo_db["users"].update_one(
                    {"id": user_id},
                    {"$addToSet": {"push_subscriptions": dict(subscription)}},
                )
            return self.find_by_id(user_id)
        with _lock:
            store = _read_local_store()
            for idx, user in enumerate(store["users"]):
                if user.get("id") != user_id:
                    continue
                subscriptions = user.get("push_subscriptions") or []
                if not any(
                    item.get("endpoint") == subscription.get("endpoint")
                    for item in subscriptions
                ):
                    subscriptions = [*subscriptions, dict(subscription)]
                store["users"][idx] = {**user, "push_subscriptions": subscriptions}
                _write_local_store(store)
                return store["users"][idx]
        return None

    def remove_push_subscription(
        self, user_id: str, endpoint: str
    ) -> Optional[Dict[str, Any]]:
        if _mongo_db is not None:
            _mongo_db["users"].update_one(
                {"id": user_id},
                {"$pull": {"push_subscriptions": {"endpoint": endpoint}}},
            )
            return self.find_by_id(user_id)
        with _lock:
            store = _read_local_store()
            for idx, user in enumerate(store["users"]):
                if user.get("id") == user_id:
                    subscriptions = [
                        item
                        for item in (user.get("push_subscriptions") or [])
                        if item.get("endpoint") != endpoint
                    ]
                    store["users"][idx] = {**user, "push_subscriptions": subscriptions}
                    _write_local_store(store)
                    return store["users"][idx]
        return None


class _EmailVerificationsRepo:
    """Preserved intact for schema and backwards compatibility."""

    def find_latest(self, email: str, purpose: str) -> Optional[Dict[str, Any]]:
        normalized = email.strip().lower()
        if _mongo_db is not None:
            return _mongo_db["email_verifications"].find_one(
                {"email": normalized, "purpose": purpose},
                {"_id": 0},
                sort=[("created_at", DESCENDING)],
            )
        store = _read_local_store()
        matches = [
            v
            for v in store["email_verifications"]
            if v.get("email") == normalized and v.get("purpose") == purpose
        ]
        matches.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return matches[0] if matches else None

    def upsert(self, record: Dict[str, Any]) -> None:
        if _mongo_db is not None:
            _mongo_db["email_verifications"].replace_one(
                {"email": record["email"], "purpose": record["purpose"]},
                dict(record),
                upsert=True,
            )
            return
        with _lock:
            store = _read_local_store()
            store["email_verifications"] = [
                v
                for v in store["email_verifications"]
                if not (
                    v.get("email") == record["email"]
                    and v.get("purpose") == record["purpose"]
                )
            ]
            store["email_verifications"].append(dict(record))
            _write_local_store(store)

    def consume_attempt(
        self, email: str, purpose: str, max_attempts: int
    ) -> Optional[Dict[str, Any]]:
        """Atomically use up one attempt; returns the record, or None if none are left."""
        normalized = email.strip().lower()
        if _mongo_db is not None:
            return _mongo_db["email_verifications"].find_one_and_update(
                {
                    "email": normalized,
                    "purpose": purpose,
                    "attempts": {"$lt": max_attempts},
                },
                {"$inc": {"attempts": 1}},
                projection={"_id": 0},
            )
        with _lock:
            store = _read_local_store()
            for record in store["email_verifications"]:
                if record.get("email") == normalized and record.get("purpose") == purpose:
                    try:
                        attempts = int(record.get("attempts", 0))
                    except (TypeError, ValueError):
                        return None
                    if attempts >= max_attempts:
                        return None
                    found = dict(record)
                    record["attempts"] = attempts + 1
                    _write_local_store(store)
                    return found
        return None

    def increment_attempts(self, email: str, purpose: str) -> None:
        normalized = email.strip().lower()
        if _mongo_db is not None:
            _mongo_db["email_verifications"].update_one(
                {"email": normalized, "purpose": purpose},
                {"$inc": {"attempts": 1}},
            )
            return
        with _lock:
            store = _read_local_store()
            for record in store["email_verifications"]:
                if (
                    record.get("email") == normalized
                    and record.get("purpose") == purpose
                ):
                    record["attempts"] = int(record.get("attempts", 0)) + 1
                    _write_local_store(store)
                    return

    def delete(self, email: str, purpose: str) -> None:
        normalized = email.strip().lower()
        if _mongo_db is not None:
            _mongo_db["email_verifications"].delete_many(
                {"email": normalized, "purpose": purpose}
            )
            return
        with _lock:
            store = _read_local_store()
            store["email_verifications"] = [
                record
                for record in store["email_verifications"]
                if not (
                    record.get("email") == normalized
                    and record.get("purpose") == purpose
                )
            ]
            _write_local_store(store)


class _AnalysesRepo:
    def insert(self, record: Dict[str, Any]) -> None:
        if _mongo_db is not None:
            _mongo_db["document_analyses"].insert_one(dict(record))
            return
        with _lock:
            store = _read_local_store()
            store["document_analyses"].insert(0, dict(record))
            _write_local_store(store)

    def list_by_user(self, user_id: str) -> List[Dict[str, Any]]:
        if _mongo_db is not None:
            return list(
                _mongo_db["document_analyses"]
                .find({"user_id": user_id}, {"_id": 0})
                .sort("created_at", DESCENDING)
            )
        store = _read_local_store()
        items = [a for a in store["document_analyses"] if a.get("user_id") == user_id]
        items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return items

    def find_by_id_for_user(
        self, analysis_id: str, user_id: str
    ) -> Optional[Dict[str, Any]]:
        if _mongo_db is not None:
            return _mongo_db["document_analyses"].find_one(
                {"analysis_id": analysis_id, "user_id": user_id}, {"_id": 0}
            )
        store = _read_local_store()
        return next(
            (
                a
                for a in store["document_analyses"]
                if a.get("analysis_id") == analysis_id and a.get("user_id") == user_id
            ),
            None,
        )

    def update_for_user(
        self, analysis_id: str, user_id: str, patch: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        clean_patch = {k: v for k, v in patch.items() if k != "_id"}
        if _mongo_db is not None:
            _mongo_db["document_analyses"].update_one(
                {"analysis_id": analysis_id, "user_id": user_id}, {"$set": clean_patch}
            )
            return self.find_by_id_for_user(analysis_id, user_id)
        with _lock:
            store = _read_local_store()
            for idx, a in enumerate(store["document_analyses"]):
                if a.get("analysis_id") == analysis_id and a.get("user_id") == user_id:
                    store["document_analyses"][idx] = {**a, **clean_patch}
                    _write_local_store(store)
                    return store["document_analyses"][idx]
        return None

    def delete_for_user(self, analysis_id: str, user_id: str) -> bool:
        if _mongo_db is not None:
            res = _mongo_db["document_analyses"].delete_one(
                {"analysis_id": analysis_id, "user_id": user_id}
            )
            return res.deleted_count > 0
        with _lock:
            store = _read_local_store()
            before = len(store["document_analyses"])
            store["document_analyses"] = [
                a
                for a in store["document_analyses"]
                if not (
                    a.get("analysis_id") == analysis_id and a.get("user_id") == user_id
                )
            ]
            if len(store["document_analyses"]) != before:
                _write_local_store(store)
                return True
        return False


class _RemindersRepo:
    def insert(self, record: Dict[str, Any]) -> None:
        if _mongo_db is not None:
            _mongo_db["reminders"].insert_one(dict(record))
            return
        with _lock:
            store = _read_local_store()
            store["reminders"].append(dict(record))
            _write_local_store(store)

    def list_by_user(self, user_id: str) -> List[Dict[str, Any]]:
        if _mongo_db is not None:
            return list(
                _mongo_db["reminders"]
                .find({"user_id": user_id}, {"_id": 0})
                .sort("remind_at", ASCENDING)
            )
        store = _read_local_store()
        items = [r for r in store["reminders"] if r.get("user_id") == user_id]
        items.sort(key=lambda x: x.get("remind_at", ""))
        return items

    def find_due_upcoming(self, now_iso: str) -> List[Dict[str, Any]]:
        if _mongo_db is not None:
            return list(
                _mongo_db["reminders"].find(
                    {
                        "status": "upcoming",
                        "remind_at": {"$lte": now_iso},
                        "notified_at": None,
                    },
                    {"_id": 0},
                )
            )
        store = _read_local_store()
        return [
            r
            for r in store["reminders"]
            if r.get("status") == "upcoming"
            and (r.get("remind_at") or "") <= now_iso
            and not r.get("notified_at")
        ]

    def find_by_id_for_user(
        self, reminder_id: str, user_id: str
    ) -> Optional[Dict[str, Any]]:
        if _mongo_db is not None:
            return _mongo_db["reminders"].find_one(
                {"id": reminder_id, "user_id": user_id}, {"_id": 0}
            )
        store = _read_local_store()
        return next(
            (
                r
                for r in store["reminders"]
                if r.get("id") == reminder_id and r.get("user_id") == user_id
            ),
            None,
        )

    def update_for_user(
        self, reminder_id: str, user_id: str, patch: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        clean_patch = {k: v for k, v in patch.items() if k != "_id"}
        if _mongo_db is not None:
            _mongo_db["reminders"].update_one(
                {"id": reminder_id, "user_id": user_id}, {"$set": clean_patch}
            )
            return self.find_by_id_for_user(reminder_id, user_id)
        with _lock:
            store = _read_local_store()
            for idx, r in enumerate(store["reminders"]):
                if r.get("id") == reminder_id and r.get("user_id") == user_id:
                    store["reminders"][idx] = {**r, **clean_patch}
                    _write_local_store(store)
                    return store["reminders"][idx]
        return None

    def delete_for_user(self, reminder_id: str, user_id: str) -> bool:
        if _mongo_db is not None:
            res = _mongo_db["reminders"].delete_one(
                {"id": reminder_id, "user_id": user_id}
            )
            return res.deleted_count > 0
        with _lock:
            store = _read_local_store()
            before = len(store["reminders"])
            store["reminders"] = [
                r
                for r in store["reminders"]
                if not (r.get("id") == reminder_id and r.get("user_id") == user_id)
            ]
            if len(store["reminders"]) != before:
                _write_local_store(store)
                return True
        return False


class _NotificationLogsRepo:
    def find_by_reminder(
        self, reminder_id: str, scheduled_for: str
    ) -> Optional[Dict[str, Any]]:
        if _mongo_db is not None:
            return _mongo_db["notification_logs"].find_one(
                {"reminder_id": reminder_id, "scheduled_for": scheduled_for},
                {"_id": 0},
            )
        store = _read_local_store()
        return next(
            (
                dict(item)
                for item in store["notification_logs"]
                if item.get("reminder_id") == reminder_id
                and item.get("scheduled_for") == scheduled_for
            ),
            None,
        )

    def update_channel(
        self,
        log: Dict[str, Any],
        channel: str,
        status: str,
        note: str,
        sent_endpoints: Optional[List[str]] = None,
        attempts: int = 1,
    ) -> None:
        channel_result: Dict[str, Any] = {
            "status": status,
            "note": note,
            "updated_at": log["sent_at"],
            "attempts": attempts,
        }
        if sent_endpoints is not None:
            channel_result["sent_endpoints"] = sent_endpoints
        if _mongo_db is not None:
            _mongo_db["notification_logs"].update_one(
                {
                    "reminder_id": log["reminder_id"],
                    "scheduled_for": log["scheduled_for"],
                },
                {
                    "$set": {
                        f"channels.{channel}": channel_result,
                        "delivery_status": status,
                        "delivery_note": note,
                        "sent_at": log["sent_at"],
                    },
                    "$setOnInsert": {
                        "id": log["id"],
                        "reminder_id": log["reminder_id"],
                        "user_id": log["user_id"],
                        "email": log["email"],
                        "scheduled_for": log["scheduled_for"],
                    },
                },
                upsert=True,
            )
            return
        with _lock:
            store = _read_local_store()
            existing = next(
                (
                    item
                    for item in store["notification_logs"]
                    if item.get("reminder_id") == log["reminder_id"]
                    and item.get("scheduled_for") == log["scheduled_for"]
                ),
                None,
            )
            if existing is None:
                existing = {
                    key: log[key]
                    for key in (
                        "id",
                        "reminder_id",
                        "user_id",
                        "email",
                        "scheduled_for",
                    )
                }
                existing["channels"] = {}
                store["notification_logs"].append(existing)
            existing.setdefault("channels", {})[channel] = channel_result
            existing["delivery_status"] = status
            existing["delivery_note"] = note
            existing["sent_at"] = log["sent_at"]
            _write_local_store(store)

    def has_delivered(self, reminder_id: str, scheduled_for: str) -> bool:
        if _mongo_db is not None:
            found = _mongo_db["notification_logs"].find_one(
                {"reminder_id": reminder_id, "scheduled_for": scheduled_for}
            )
            return found is not None
        store = _read_local_store()
        return any(
            n.get("reminder_id") == reminder_id
            and n.get("scheduled_for") == scheduled_for
            for n in store["notification_logs"]
        )

    def insert(self, log: Dict[str, Any]) -> None:
        if _mongo_db is not None:
            try:
                _mongo_db["notification_logs"].insert_one(dict(log))
            except DuplicateKeyError:
                pass
            return
        with _lock:
            store = _read_local_store()
            exists = any(
                n.get("reminder_id") == log.get("reminder_id")
                and n.get("scheduled_for") == log.get("scheduled_for")
                for n in store["notification_logs"]
            )
            if not exists:
                store["notification_logs"].append(dict(log))
                _write_local_store(store)

    def list_by_user(self, user_id: str) -> List[Dict[str, Any]]:
        if _mongo_db is not None:
            return list(
                _mongo_db["notification_logs"]
                .find({"user_id": user_id}, {"_id": 0})
                .sort("sent_at", DESCENDING)
                .limit(30)
            )
        store = _read_local_store()
        items = [n for n in store["notification_logs"] if n.get("user_id") == user_id]
        items.sort(key=lambda x: x.get("sent_at", ""), reverse=True)
        return items[:30]


class _NotificationsRepo:
    def create_once(self, notification: Dict[str, Any]) -> None:
        if _mongo_db is not None:
            try:
                _mongo_db["notifications"].insert_one(dict(notification))
            except DuplicateKeyError:
                return
            return
        with _lock:
            store = _read_local_store()
            exists = any(
                item.get("user_id") == notification.get("user_id")
                and item.get("reminder_id") == notification.get("reminder_id")
                and item.get("scheduled_for") == notification.get("scheduled_for")
                for item in store["notifications"]
            )
            if not exists:
                store["notifications"].insert(0, dict(notification))
                _write_local_store(store)

    def list_by_user(self, user_id: str) -> List[Dict[str, Any]]:
        if _mongo_db is not None:
            return list(
                _mongo_db["notifications"]
                .find({"user_id": user_id}, {"_id": 0})
                .sort("created_at", DESCENDING)
                .limit(50)
            )
        store = _read_local_store()
        items = [n for n in store["notifications"] if n.get("user_id") == user_id]
        items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return items[:50]

    def mark_read_for_user(
        self, notification_id: str, user_id: str, read_at: str
    ) -> Optional[Dict[str, Any]]:
        if _mongo_db is not None:
            _mongo_db["notifications"].update_one(
                {"id": notification_id, "user_id": user_id},
                {"$set": {"read_at": read_at}},
            )
            return _mongo_db["notifications"].find_one(
                {"id": notification_id, "user_id": user_id}, {"_id": 0}
            )
        with _lock:
            store = _read_local_store()
            for idx, item in enumerate(store["notifications"]):
                if item.get("id") == notification_id and item.get("user_id") == user_id:
                    store["notifications"][idx] = {**item, "read_at": read_at}
                    _write_local_store(store)
                    return store["notifications"][idx]
        return None

    def mark_all_read_for_user(self, user_id: str, read_at: str) -> int:
        if _mongo_db is not None:
            result = _mongo_db["notifications"].update_many(
                {"user_id": user_id, "read_at": None},
                {"$set": {"read_at": read_at}},
            )
            return result.modified_count
        with _lock:
            store = _read_local_store()
            changed = 0
            for idx, item in enumerate(store["notifications"]):
                if item.get("user_id") == user_id and item.get("read_at") is None:
                    store["notifications"][idx] = {**item, "read_at": read_at}
                    changed += 1
            if changed:
                _write_local_store(store)
            return changed


class _OfficialSourcesRepo:
    def list_all(self) -> List[Dict[str, Any]]:
        if _mongo_db is not None:
            docs = list(_mongo_db["official_sources"].find({}, {"_id": 0}))
            if docs:
                return docs
        return _read_local_store()["official_sources"]


class _GovernmentSchemesRepo:
    def list_all(self) -> List[Dict[str, Any]]:
        if _mongo_db is not None:
            docs = list(_mongo_db["government_schemes"].find({}, {"_id": 0}))
            if docs:
                return docs
        return _read_local_store()["government_schemes"]


class DatabaseFacade:
    users = _UsersRepo()
    email_verifications = _EmailVerificationsRepo()
    analyses = _AnalysesRepo()
    reminders = _RemindersRepo()
    notification_logs = _NotificationLogsRepo()
    notifications = _NotificationsRepo()
    official_sources = _OfficialSourcesRepo()
    government_schemes = _GovernmentSchemesRepo()


db = DatabaseFacade()
