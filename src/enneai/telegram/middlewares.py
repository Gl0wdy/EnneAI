from typing import Any, Awaitable, Callable
from datetime import datetime as dt, timezone

from enneai.db.repositories import UserRepository

from aiogram import BaseMiddleware
from aiogram.types import Message


user_rep = UserRepository()

class UserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Message, dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: dict[str, Any],
    ) -> Any:
        user_id = event.from_user.id
        user = await user_rep.get_by_id(user_id)
        if user is None:
            user = await user_rep.create(
                id=user_id,
                username=event.from_user.username
            )
        elif user.burmaldate != dt.now(timezone.utc).date():
            user.request_remain = user.request_limit
            user.questionnaire_remain = user.questionnaire_limit
            user.burmaldate = dt.now(timezone.utc).date()
            await user.save()

        data['user'] = user

        result = await handler(event, data)
        return result