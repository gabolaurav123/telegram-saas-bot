"""One-time promotions and the regular plan offered at renewal."""
from __future__ import annotations

from decimal import InvalidOperation
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings
from app.models.enums import PaymentProvider, PaymentRequestStatus
from app.models.membership import Membership
from app.models.payment_request import PaymentRequest
from app.models.plan import Plan
from app.models.user import User
from app.services.currency import plan_price_to_stars
from app.services.plans import list_plans
from app.utils.i18n import t
from app.utils.text import h, money, slugify
from app.utils.time import utc_now

OFFER_USED = "Black Friday es una oferta de una sola vez. Para continuar, elige 1 MES VIP en /plans."


class PlanIdentity(Protocol):
    slug: str
    name: str


def _keys(plan: PlanIdentity) -> set[str]:
    # Slugs survive display-name changes. Ignore decorative characters and spaces.
    return {slugify(value or "").replace("-", "") for value in (plan.slug, plan.name)}


def is_black_friday(plan: PlanIdentity) -> bool:
    return any("blackfriday" in key for key in _keys(plan))


def is_monthly_vip(plan: Plan) -> bool:
    return "1mesvip" in _keys(plan) and not is_black_friday(plan)


def monthly_vip(plans: list[Plan]) -> Plan | None:
    matches = [plan for plan in plans if plan.is_active and is_monthly_vip(plan)]
    return matches[0] if len(matches) == 1 else None


async def renewal_plan(session: AsyncSession, original: Plan) -> Plan | None:
    if is_black_friday(original):
        return monthly_vip(await list_plans(session, only_active=True))
    return original if original.is_active else None


async def has_used_offer(session: AsyncSession, user_id: int) -> bool:
    # Include cancelled, replaced and expired subscriptions, even for a recreated offer.
    history = select(Membership.plan_id).where(Membership.user_id == user_id).union(
        select(PaymentRequest.plan_id).where(
            PaymentRequest.user_id == user_id, PaymentRequest.status == PaymentRequestStatus.APPROVED,
        )
    )
    rows = await session.execute(select(Plan.slug, Plan.name).where(Plan.id.in_(history)))
    return any(is_black_friday(row) for row in rows)


async def plans_for_user(session: AsyncSession, user_id: int, *, renewing: bool = False) -> list[Plan]:
    plans = await list_plans(session, only_active=True)
    if renewing or (any(map(is_black_friday, plans)) and await has_used_offer(session, user_id)):
        return [plan for plan in plans if not is_black_friday(plan)]
    return plans


async def check_offer(
    session: AsyncSession, user_id: int, plan: Plan, metadata: dict | None = None,
    *, reviewing_proof: bool = False,
) -> None:
    if not is_black_friday(plan):
        return
    data = metadata or {}
    if data.get("request_kind") == "renewal" or data.get("renewal_membership_id"):
        raise ValueError(OFFER_USED)
    # An original receipt already submitted while the offer was live may still be reviewed.
    if not reviewing_proof and not plan.is_active:
        raise ValueError(OFFER_USED)
    await session.scalar(select(User.id).where(User.id == user_id).with_for_update())
    if await has_used_offer(session, user_id):
        raise ValueError(OFFER_USED)
    # Two different invoices (or a receipt approval while Stars is settling)
    # must not both authorize the same offer. An abandoned checkout times out.
    reservations = await session.execute(
        select(Plan.slug, Plan.name, PaymentRequest.metadata_json)
        .join(PaymentRequest, PaymentRequest.plan_id == Plan.id)
        .where(PaymentRequest.user_id == user_id, PaymentRequest.status == PaymentRequestStatus.INVOICE_CREATED)
    )
    for row in reservations:
        if is_black_friday(row) and (row.metadata_json or {}).get("offer_reserved_until", 0) > utc_now().timestamp():
            raise ValueError("Hay un pago de Black Friday en proceso. Espera su confirmación.")


def stars_quote(plan: Plan, settings: Settings):
    if settings.telegram_stars_enabled and any(
        item.is_active and item.provider == PaymentProvider.TELEGRAM_STARS for item in plan.payment_methods
    ):
        try:
            return plan_price_to_stars(plan, settings)
        except (ValueError, InvalidOperation):
            pass
    return None


def available_methods(plan: Plan, settings: Settings) -> list:
    stars = stars_quote(plan, settings)
    return [method for method in plan.payment_methods if
            method.is_active and (method.provider != PaymentProvider.TELEGRAM_STARS or stars is not None)]


def renewal_text(original: Plan, target: Plan, language: str) -> str:
    intro = t(language, "renew.one_time") + "\n\n" if is_black_friday(original) else ""
    return (
        intro + t(language, "renew.title", plan=h(target.name))
        + f"\n<b>{h(money(target.price, target.currency))}</b> · "
        + t(language, "renew.days", days=target.duration_days)
        + "\n\n" + t(language, "renew.select_payment")
    )
