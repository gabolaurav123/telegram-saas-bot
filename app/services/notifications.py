from __future__ import annotations

import logging
from collections.abc import Iterable

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings
from app.keyboards.admin import payment_review_keyboard
from app.keyboards.user import renewal_keyboard
from app.models.admin import Admin
from app.models.enums import ProofKind
from app.models.membership import Membership
from app.models.payment_request import PaymentRequest
from app.models.plan import Plan
from app.services.admins import list_admins, permissions_for
from app.services.renewals import available_methods, is_black_friday
from app.utils.text import h, money
from app.utils.time import human_datetime

logger = logging.getLogger(__name__)


def _unique_chat_ids(values: Iterable[int | None]) -> list[int]:
    seen: set[int] = set()
    result: list[int] = []
    for value in values:
        if value is None or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


async def notify_admins_about_payment(
    *,
    bot: Bot,
    session: AsyncSession,
    request: PaymentRequest,
    settings: Settings,
) -> None:
    chat_ids = await admin_chat_ids(session, settings, permission="review_payments")
    if not chat_ids:
        logger.warning("No admin chat IDs configured for payment notifications")
        return

    caption = (
        "<b>Nueva solicitud de pago</b>\n\n"
        f"ID: <code>{request.id}</code>\n"
        f"Tipo: <b>{'Renovacion' if request.metadata_json.get('request_kind') == 'renewal' else 'Compra'}</b>\n"
        f"Usuario: {h(request.user.display_name)}\n"
        f"Telegram ID: <code>{request.user.telegram_id}</code>\n"
        f"Plan: <b>{h(request.plan.name)}</b>\n"
        f"Metodo: {h(request.payment_method.name)}\n"
        f"Monto: {money(request.amount, request.currency)}\n"
        f"Fecha: {human_datetime(request.submitted_at, settings.app_timezone)}"
    )
    if request.receipt_warning_count:
        caption += (
            "\n\n<b>Advertencias antifraude</b>\n"
            f"Alertas: <b>{request.receipt_warning_count}</b>\n"
            f"SHA256: <code>{h(request.receipt_sha256 or '-')}</code>"
        )
    keyboard = payment_review_keyboard(request.id, request.user.telegram_id)

    for chat_id in chat_ids:
        try:
            if request.proof_kind == ProofKind.PHOTO:
                await bot.send_photo(
                    chat_id=chat_id,
                    photo=request.proof_file_id,
                    caption=caption,
                    reply_markup=keyboard,
                )
            else:
                await bot.send_document(
                    chat_id=chat_id,
                    document=request.proof_file_id,
                    caption=caption,
                    reply_markup=keyboard,
                )
        except TelegramAPIError:
            logger.exception("Could not notify admin chat %s about payment %s", chat_id, request.id)


async def admin_chat_ids(session: AsyncSession, settings: Settings, *, permission: str | None = None) -> list[int]:
    admins: list[Admin] = await list_admins(session)
    return _unique_chat_ids(
        [
            settings.admin_notification_chat_id,
            *settings.owner_ids,
            *(admin.telegram_id for admin in admins if permission is None or getattr(permissions_for(admin.role), permission)),
        ]
    )


async def notify_admins(
    *,
    bot: Bot,
    session: AsyncSession,
    settings: Settings,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    disable_web_page_preview: bool = True,
) -> list[Message]:
    messages: list[Message] = []
    chat_ids = await admin_chat_ids(session, settings)
    if not chat_ids:
        logger.warning("No admin chat IDs configured")
        return messages
    for chat_id in chat_ids:
        try:
            sent = await bot.send_message(
                chat_id,
                text,
                reply_markup=reply_markup,
                disable_web_page_preview=disable_web_page_preview,
            )
        except TelegramAPIError:
            logger.exception("Could not notify admin chat %s", chat_id)
            continue
        messages.append(sent)
    return messages


async def send_admin_log(
    *,
    bot: Bot,
    session: AsyncSession,
    settings: Settings,
    title: str,
    lines: list[str],
) -> list[Message]:
    text = f"<b>{h(title)}</b>\n\n" + "\n".join(lines)
    return await notify_admins(bot=bot, session=session, settings=settings, text=text)


async def send_access_links(
    *,
    bot: Bot,
    user_telegram_id: int,
    membership: Membership,
    links: list[tuple[str, str]],
    settings: Settings,
) -> None:
    if links:
        link_lines = "\n".join(f"- <b>{h(title)}</b>: {h(link)}" for title, link in links)
    else:
        link_lines = (
            "El pago fue aprobado y aún no hay enlaces disponibles. "
            "Contacta soporte para recibir acceso."
        )
    text = (
        "<b>Pago aprobado</b>\n\n"
        f"Tu membresia <b>{h(membership.plan.name)}</b> esta activa.\n"
        f"Vence: {human_datetime(membership.expires_at, settings.app_timezone)}\n\n"
        f"Enlaces temporales de un solo uso. Son validos al menos {max(10, settings.approved_invite_link_ttl_hours)} horas "
        "y se invalidan automaticamente cuando entras correctamente:\n"
        f"{link_lines}"
    )
    await bot.send_message(user_telegram_id, text, disable_web_page_preview=True)


async def send_payment_rejected(
    *,
    bot: Bot,
    user_telegram_id: int,
    reason: str,
) -> None:
    await bot.send_message(
        user_telegram_id,
        "<b>Comprobante rechazado</b>\n\n"
        f"Motivo: {h(reason)}\n\n"
        "Puedes iniciar la compra nuevamente desde /plans y enviar otro comprobante.",
    )


def _renewal_notice(
    membership: Membership, settings: Settings, regular: Plan | None,
) -> tuple[str, InlineKeyboardMarkup]:
    promo = is_black_friday(membership.plan)
    target = regular if promo else membership.plan
    available = bool(target and target.is_active and available_methods(target, settings))
    keyboard = renewal_keyboard(
        membership.id, membership.user.preferred_language, available=available,
        target_name=target.name if promo and target else None,
    )
    text = "Black Friday fue una oferta de una sola vez. " if promo else ""
    if available:
        text += (
            f"Puedes continuar con <b>{h(target.name)}</b> por "
            f"<b>{h(money(target.price, target.currency))}</b> durante {target.duration_days} días."
        )
    else:
        text += "Consulta los planes disponibles o escribe al chat para recibir ayuda."
    return text, keyboard


async def send_membership_reminder(
    *,
    bot: Bot,
    membership: Membership,
    days_before: int,
    settings: Settings,
    regular: Plan | None = None,
) -> None:
    notice, keyboard = _renewal_notice(membership, settings, regular)
    if is_black_friday(membership.plan) and regular:
        notice += "\nSi renuevas antes del vencimiento, conservas tus días restantes."
    await bot.send_message(
        membership.user.telegram_id,
        "<b>Tu membresía está por vencer</b>\n\n"
        f"Tu plan <b>{h(membership.plan.name)}</b> vence el "
        f"{human_datetime(membership.expires_at, settings.app_timezone)}.\n\n{notice}",
        reply_markup=keyboard,
    )


async def send_membership_expired(
    *,
    bot: Bot,
    membership: Membership,
    settings: Settings,
    regular: Plan | None = None,
) -> None:
    notice, keyboard = _renewal_notice(membership, settings, regular)
    await bot.send_message(
        membership.user.telegram_id,
        "<b>Membresía vencida</b>\n\n"
        f"Tu plan <b>{h(membership.plan.name)}</b> venció el "
        f"{human_datetime(membership.expires_at, settings.app_timezone)}.\n\n{notice}",
        reply_markup=keyboard,
    )
