import asyncio

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage

from enneai.telegram import (
    admin_router,
    premium_router,
    router,
    typology_router,
    UserMiddleware,
)
from enneai.config import (
    TELEGRAM_DEBUG_TOKEN,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_ADMIN_ID,
    MONGO_URI,
    OPENROUTER_API_KEY,
    ENCRYPTION_KEY,
)
from enneai.db import MongoDB
from enneai.db.repositories import UserRepository
from enneai.ai.rag.query import warmup
from enneai.ai.llm.keys_rotation import KeyRotator
from enneai.ai.llm.settings import load_model_settings

from enneai.telegram.utils.custom_emoji import html_with_emoji
from enneai.utils.encryption import Encryptor
from enneai.utils.logger import logger


bot = Bot(
    token=TELEGRAM_DEBUG_TOKEN,
    default=DefaultBotProperties(
        parse_mode="Markdown",
        link_preview_is_disabled=True,
    ),
)
dp = Dispatcher(storage=MemoryStorage())

mongo = MongoDB(
    uri=MONGO_URI,
    database="enneai",
)

@dp.startup()
async def startup():
    await warmup()

    await bot.delete_webhook(
        drop_pending_updates=True,
    )

    await bot.send_message(
        TELEGRAM_ADMIN_ID,
        html_with_emoji("✅ Бот запущен"),
        parse_mode="HTML",
    )


@dp.shutdown()
async def shutdown():
    await bot.send_message(
        TELEGRAM_ADMIN_ID,
        html_with_emoji("❌ Бот остановлен"),
        parse_mode="HTML",
    )

    await mongo.close()


async def load_api_keys(user_repo: UserRepository, encryptor: Encryptor) -> list[str]:
    users = await user_repo.get_all()
    keys = []
    for user in users:
        if not user.encrypted_key:
            continue
        try:
            key = encryptor.decrypt(user.encrypted_key).strip()
        except Exception:
            logger.warning("Не смог расшифровать ключ пользователя {}", user.tg_id)
            continue
        if key and key not in keys:
            keys.append(key)
    return keys


async def main():
    dp.include_router(admin_router)
    dp.include_router(typology_router)
    dp.include_router(premium_router)
    dp.include_router(router)

    dp.message.middleware(
        UserMiddleware()
    )
    dp.callback_query.middleware(
        UserMiddleware()
    ) 
    await mongo.init()
    await load_model_settings()
    encryptor = Encryptor(ENCRYPTION_KEY)
    user_repo = UserRepository()
    mongo_keys = await load_api_keys(user_repo, encryptor)
    system_keys = [key.strip() for key in OPENROUTER_API_KEY.split(',') if key.strip()]
    all_keys = []
    for key in [*mongo_keys, *system_keys]:
        if key and key not in all_keys:
            all_keys.append(key)
    keychain = KeyRotator(all_keys)

    logger.info("Starting bot with {} API keys", len(keychain.keys))
    await dp.start_polling(
        bot,
        skip_updates=True,
        keychain=keychain
    )


if __name__ == "__main__":
    asyncio.run(main())
