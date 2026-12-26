"""Issue monthly VIP access from a verified support message without recording a sale."""
from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings
from app.models.enums import CRMStatus, LogAction, PaymentRequestStatus, UserStatus
from app.models.generated_invite_link import GeneratedInviteLink
from app.models.membership import Membership
from app.models.messaging import InboxMessage
from app.models.payment_request import PaymentRequest
from app.models.plan import Plan
from app.models.support import SupportReplyMap
from app.models.user import User
from app.services.channels import create_invite_links_for_plan
from app.services.crm import set_crm_status
from app.services.logs import log_event
from app.services.memberships import activate_membership, active_chat_ids, get_active_memberships
from app.services.plans import list_plans
from app.services.renewals import is_black_friday, is_monthly_vip, monthly_vip
from app.utils.text import h
from app.utils.time import human_datetime, utc_now


@dataclass
class SupportAccess:
    user: User
    inbox: InboxMessage
    regular: Plan | None
    current: Membership | None
    pending: bool

    @property
    def sent(self) -> bool:
        return bool(self.inbox.metadata_json.get("support_access"))

    @property
    def current_id(self) -> int | None:
        return self.current.id if self.current else None


async def support_access_for_message(
    session: AsyncSession, *, admin_chat_id: int, message_id: int, user_id: int,
) -> SupportAccess:
    # A callback can only act on the sender of this copy. All staff copies
    # point to one inbox row, which also serves as the delivery receipt.
    mapping = await session.scalar(
        select(SupportReplyMap.metadata_json).where(
            SupportReplyMap.admin_chat_id == admin_chat_id,
            SupportReplyMap.admin_message_id == message_id,
            SupportReplyMap.user_id == user_id,
        )
    )
    inbox_id = (mapping or {}).get("inbox_message_id")
    if not inbox_id:
        raise ValueError("No se encontró el mensaje original de este usuario.")
    user = await session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None or user.status != UserStatus.ACTIVE:
        raise ValueError("No se puede enviar acceso a una cuenta bloqueada o suspendida.")
    inbox = await session.scalar(
        select(InboxMessage).where(
            InboxMessage.id == inbox_id, InboxMessage.user_id == user.id,
            InboxMessage.direction == "USER_TO_ADMIN",
        ).with_for_update().execution_options(populate_existing=True)
    )
    if inbox is None:
        raise ValueError("No se encontró el mensaje original.")
    regular = monthly_vip(await list_plans(session, only_active=True))
    current = next((
        m for m in await get_active_memberships(session, user.id)
        if is_monthly_vip(m.plan) or is_black_friday(m.plan)
    ), None)
    pending_plans = await session.scalars(
        select(Plan).join(PaymentRequest, PaymentRequest.plan_id == Plan.id)
        .where(PaymentRequest.user_id == user.id, PaymentRequest.status == PaymentRequestStatus.PENDING)
    )
    pending = any(is_monthly_vip(plan) or is_black_friday(plan) for plan in pending_plans)
    return SupportAccess(user, inbox, regular, current, pending)


async def send_support_access(
    session: AsyncSession, *, bot: Bot, settings: Settings, access: SupportAccess,
    actor: User, action: str,
) -> None:
    if access.sent:
        raise ValueError("Ya se envió el acceso para este mensaje.")
    user, inbox, regular = access.user, access.inbox, access.regular
    if access.current and action == f"resend:{access.current.id}":
        membership = access.current
        plan = membership.plan
    elif regular and not access.pending and action == f"grant:{regular.id}:{access.current_id or 0}":
        plan = regular
        membership = await activate_membership(
            session, user=user, plan=plan, payment_request=None,
            access_payload={"source": "support", "approved_by": actor.telegram_id, "inbox_message_id": inbox.id},
        )
        await set_crm_status(
            session, user=user, status=CRMStatus.ACTIVE, actor_user_id=actor.id,
            reason="support_access", metadata={"membership_id": membership.id},
        )
    else:
        raise ValueError("Cambió la membresía o el pago. Cancela y vuelve a abrir las opciones.")

    destinations = active_chat_ids(plan)
    if not destinations:
        raise ValueError("El plan no tiene un canal o grupo activo. Revisa el plan antes de enviar.")
    links: dict[int, tuple[str, str]] = {}
    now = utc_now()
    unused = await session.scalars(
        select(GeneratedInviteLink).where(
            GeneratedInviteLink.membership_id == membership.id,
            GeneratedInviteLink.telegram_chat_id.in_(destinations),
            GeneratedInviteLink.revoked_at.is_(None),
            GeneratedInviteLink.join_confirmed.is_(False),
            GeneratedInviteLink.is_used.is_(False),
        ).order_by(GeneratedInviteLink.expire_at.desc()).with_for_update()
    )
    for invite in unused:
        if invite.expire_at <= now:
            invite.revoked_at = now
            invite.revoked_reason = "replaced_from_support"
        else:
            links.setdefault(invite.telegram_chat_id, (invite.chat_title, invite.invite_link))

    created: list[GeneratedInviteLink] = []
    try:
        if destinations - links.keys():
            created = await create_invite_links_for_plan(
                bot=bot, session=session, plan=plan, user=user, membership=membership,
                payment_request=None, approved_by=actor, settings=settings, skip_chat_ids=set(links),
            )
        if len(links) + len(created) != len(destinations):
            raise ValueError("No pude generar todos los enlaces. Revisa los permisos del bot en el canal.")
        receipt = {
            "membership_id": membership.id, "actor_id": actor.id, "action": action,
            "sent_at": utc_now().isoformat(), "created": len(created), "reused": len(links),
        }
        inbox.metadata_json = {**inbox.metadata_json, "support_access": receipt}
        await log_event(
            session, LogAction.SUPPORT_REPLY, "Acceso VIP enviado desde soporte",
            actor_user_id=actor.id, target_user_id=user.id,
            details={**receipt, "inbox_message_id": inbox.id},
        )
        await session.flush()
        keyboard = InlineKeyboardBuilder()
        for item in created:
            links[item.telegram_chat_id] = (item.chat_title, item.invite_link)
        for title, url in links.values():
            keyboard.button(text=f"Entrar a {title}"[:64], url=url)
        keyboard.adjust(1)
        await bot.send_message(
            user.telegram_id,
            f"<b>Tu acceso a {h(plan.name)}</b>\n\n"
            f"Membresía vigente hasta el {human_datetime(membership.expires_at, settings.app_timezone)}.\n"
            "Usa el botón para entrar. El enlace es temporal y de un solo uso.",
            reply_markup=keyboard.as_markup(), protect_content=True,
        )
    except Exception:
        # Never invalidate an earlier invite that was already in the user's hands.
        for item in created:
            with suppress(TelegramAPIError):
                await bot.revoke_chat_invite_link(item.telegram_chat_id, item.invite_link)
        raise
