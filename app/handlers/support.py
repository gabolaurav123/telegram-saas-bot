from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings
from app.filters.support_reply import SupportReplyTargetFilter
from app.models.enums import DeliveryStatus, LogAction, Role, UserStatus
from app.models.user import User
from app.services.admins import get_role, permissions_for, require_role
from app.services.logs import log_event
from app.services.quick_replies import get_quick_reply_by_command
from app.services.support import bridge_admin_reply, forward_user_message_to_admins
from app.services.users import ban_user, get_or_create_user

reply_router = Router(name="support_replies")
router = Router(name="support")


@router.callback_query(F.data.startswith("support:ban:"))
async def cb_ban_support_user(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
) -> None:
    try:
        await require_role(session, callback.from_user.id, settings, Role.ADMIN)
    except PermissionError:
        await callback.answer("No tienes permiso para banear usuarios.", show_alert=True)
        return
    user_id = int(callback.data.rsplit(":", 1)[-1])
    user = await session.get(User, user_id, with_for_update=True)
    if user is None:
        await callback.answer("Usuario no encontrado.", show_alert=True)
        return
    if await get_role(session, user.telegram_id, settings) is not None:
        await callback.answer("No se puede banear a un administrador.", show_alert=True)
        return
    if user.status != UserStatus.BANNED:
        actor = await get_or_create_user(session, callback.from_user)
        await ban_user(session, user, actor_user_id=actor.id)
        await log_event(
            session,
            LogAction.USER_BANNED,
            "Usuario baneado desde soporte",
            actor_user_id=actor.id,
            target_user_id=user.id,
            details={"source": "support"},
        )
        await session.commit()
    await callback.answer("Usuario baneado.")
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramAPIError:
            pass


@reply_router.message(SupportReplyTargetFilter())
async def admin_reply_bridge(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
) -> None:
    if message.from_user is None:
        return
    role = await get_role(session, message.from_user.id, settings)
    if role is None or not permissions_for(role).support:
        await message.reply("No tienes permisos para responder conversaciones de soporte.")
        return
    admin_user = await get_or_create_user(session, message.from_user)
    quick_reply = None
    if message.text and message.text.startswith("/"):
        quick_reply = await get_quick_reply_by_command(session, message.text.split()[0])
    outbound = await bridge_admin_reply(
        bot=message.bot,
        session=session,
        admin_message=message,
        admin_user=admin_user,
        override_text=quick_reply.body if quick_reply else None,
    )
    if outbound is None:
        await message.reply("No se encontro el usuario asociado a este mensaje.")
        return

    # A support reply is intentional and takes precedence over an abandoned admin form.
    await state.clear()
    if outbound.status == DeliveryStatus.SENT:
        await message.reply("Respuesta enviada al usuario.")
    elif outbound.status == DeliveryStatus.BLOCKED:
        await message.reply("No se pudo responder: el usuario bloqueo o detuvo el bot.")
    else:
        await message.reply("No se pudo enviar la respuesta. Revisa los logs e intenta nuevamente.")


@router.message(F.chat.type == "private")
async def user_support_catchall(message: Message, session: AsyncSession, settings: Settings) -> None:
    if message.from_user is None:
        return
    if message.text and message.text.startswith("/"):
        return
    role = await get_role(session, message.from_user.id, settings)
    if role is not None and permissions_for(role).support:
        return
    user = await get_or_create_user(session, message.from_user)
    count = await forward_user_message_to_admins(
        bot=message.bot,
        session=session,
        settings=settings,
        user=user,
        message=message,
    )
    await message.answer(
        "Mensaje enviado a soporte." if count else "No hay administradores disponibles para soporte."
    )
