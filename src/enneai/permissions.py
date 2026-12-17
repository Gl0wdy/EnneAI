from enneai.config import TELEGRAM_ADMIN_ID
from enneai.db.repositories import UserRepository


_user_rep = UserRepository()


def is_privileged_user(user) -> bool:
    return user.tg_id == TELEGRAM_ADMIN_ID or bool(getattr(user, "is_admin", False))


async def is_bot_admin(user_id: int) -> bool:
    if user_id == TELEGRAM_ADMIN_ID:
        return True
    user = await _user_rep.get_by_telegram_id(user_id)
    return bool(user and user.is_admin)
