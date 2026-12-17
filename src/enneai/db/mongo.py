from bson import ObjectId
from bson.dbref import DBRef
from pymongo import AsyncMongoClient
from beanie import init_beanie

from enneai.utils.logger import logger

from enneai.db.models import (
    AdminStatsSnapshot,
    GlobalSettings,
    Group,
    GroupMessage,
    PersonalTypology,
    PremiumPayment,
    User,
    UserMessage,
)


class MongoDB:
    def __init__(
        self,
        uri: str,
        database: str,
    ):
        self.client = AsyncMongoClient(uri)
        self.db = self.client[database]


    async def _migrate_legacy_users(self) -> None:
        users = self.db["users"]
        async for doc in users.find({}):
            raw_id = doc.get("_id")
            tg_id = doc.get("tg_id")
            if tg_id is None:
                if isinstance(raw_id, int) and not isinstance(raw_id, bool):
                    tg_id = raw_id
                elif isinstance(raw_id, str) and raw_id.isdigit():
                    tg_id = int(raw_id)
            if not isinstance(tg_id, int) or isinstance(tg_id, bool):
                if not isinstance(raw_id, ObjectId):
                    logger.warning("Skipping legacy user with unrecognized id: {!r}", raw_id)
                continue

            has_legacy_id = not isinstance(raw_id, ObjectId)
            if not has_legacy_id and doc.get("tg_id") == tg_id:
                continue

            data = {key: value for key, value in doc.items() if key != "_id"}
            data["tg_id"] = tg_id
            data.setdefault("username", str(tg_id))

            existing = await users.find_one(
                {"tg_id": tg_id, "_id": {"$ne": raw_id}}
            )
            if existing is not None:
                patch = {}
                for field in (
                    "encrypted_key",
                    "premium_until",
                    "premium_plan",
                    "premium_charge_id",
                    "typologies",
                    "is_admin",
                    "settings",
                ):
                    value = data.get(field)
                    old_value = existing.get(field)
                    if value and not old_value:
                        patch[field] = value
                if patch:
                    await users.update_one({"_id": existing["_id"]}, {"$set": patch})
                await users.delete_one({"_id": raw_id})
                logger.info("Merged legacy user {} into existing record", tg_id)
                continue

            await users.insert_one({"_id": ObjectId(), **data})
            await users.delete_one({"_id": raw_id})
            logger.info("Migrated legacy user {} to ObjectId record", tg_id)

    async def _resolve_message_user_id(self, doc: dict) -> int | None:
        user_value = doc.get("user_id")
        if isinstance(user_value, int) and not isinstance(user_value, bool):
            return user_value
        raw_user = doc.get("user")
        raw_id = None
        if isinstance(raw_user, DBRef):
            raw_id = raw_user.id
        elif isinstance(raw_user, dict):
            raw_id = raw_user.get("$id", raw_user.get("id"))
        elif raw_user is not None:
            raw_id = raw_user
        if isinstance(raw_id, ObjectId):
            user_doc = await self.db["users"].find_one({"_id": raw_id})
            if user_doc and isinstance(user_doc.get("tg_id"), int):
                return user_doc["tg_id"]
            return None
        if isinstance(raw_id, int) and not isinstance(raw_id, bool):
            return raw_id
        if isinstance(raw_id, str) and raw_id.isdigit():
            return int(raw_id)
        return None

    async def _migrate_legacy_messages(self) -> None:
        for collection_name in ("user_messages", "group_messages"):
            collection = self.db[collection_name]
            async for doc in collection.find({"$or": [{"user_id": {"$exists": False}}, {"user_id": None}]}):
                tg_id = await self._resolve_message_user_id(doc)
                if tg_id is None:
                    logger.warning(
                        "Legacy message {} in {} has no resolvable user; using 0",
                        doc.get("_id"),
                        collection_name,
                    )
                    tg_id = 0
                update = {"$set": {"user_id": tg_id}}
                if "user" in doc:
                    update["$unset"] = {"user": ""}
                await collection.update_one({"_id": doc["_id"]}, update)

    async def init(self):   # интересный нейминг
        await self._migrate_legacy_users()
        await self._migrate_legacy_messages()
        await init_beanie(  # и что тебе не нравится.
            database=self.db,
            document_models=[
                User,
                UserMessage,
                Group,
                GroupMessage,
                AdminStatsSnapshot,
                GlobalSettings,
                PersonalTypology,
                PremiumPayment,
            ],
        )


    async def close(self):
        await self.client.close()