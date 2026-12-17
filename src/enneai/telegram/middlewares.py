from typing import Any, Awaitable, Callable

from enneai.db.repositories import UserRepository

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message


user_rep = UserRepository()


def _is_private_event(event) -> bool:
    if isinstance(event, Message):
        return event.chat.type == "private"
    if isinstance(event, CallbackQuery) and isinstance(event.message, Message):
        return event.message.chat.type == "private"
    return False


class UserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Message, dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: dict[str, Any],
    ) -> Any:
        user_id = event.from_user.id
        private_event = _is_private_event(event)
        user = await user_rep.get_by_telegram_id(user_id)
        if user is None:
            user = await user_rep.create(
                tg_id=user_id,
                username=event.from_user.full_name,
                registered=private_event,
            )
        elif private_event and not user.registered:
            user.registered = True
            await user.save()

        data['user'] = user

        result = await handler(event, data)
        return result
