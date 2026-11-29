from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy import select

from app.models.enums import UserStatus
from app.models.user import User


class UserBanMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: Message | CallbackQuery,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Message) and (
            event.chat.type != "private" or event.successful_payment or event.refunded_payment
        ):
            return await handler(event, data)
        if event.from_user is not None and event.from_user.id not in data["settings"].owner_ids:
            status = await data["session"].scalar(
                select(User.status).where(User.telegram_id == event.from_user.id)
            )
            if status == UserStatus.BANNED:
                if isinstance(event, CallbackQuery):
                    await event.answer("Tu acceso al bot está bloqueado.", show_alert=True)
                return None
        return await handler(event, data)
