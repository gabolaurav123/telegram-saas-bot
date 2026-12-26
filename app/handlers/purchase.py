from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, PreCheckoutQuery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.settings import Settings
from app.keyboards.user import (
    cancel_purchase_keyboard,
    main_menu_keyboard,
    renewal_payment_methods_keyboard,
)
from app.models.enums import CRMStatus, LogAction, PaymentProvider, ProofKind
from app.models.membership import Membership
from app.models.plan import Plan
from app.services.crm import record_funnel_event, set_crm_status
from app.services.logs import log_event
from app.services.notifications import notify_admins_about_payment
from app.services.notifications import send_access_links
from app.services.payment_methods import get_payment_method
from app.services.payment_service import PaymentService
from app.services.payments import get_payment_request
from app.services.plans import get_plan
from app.services.renewals import available_methods, check_offer, is_black_friday, renewal_plan, renewal_text
from app.services.users import get_or_create_user
from app.states.purchase import PurchaseStates
from app.utils.i18n import t
from app.utils.text import DEFAULT_PAYMENT_TEMPLATE, h, money, render_template

router = Router(name="purchase")
stars_router = Router(name="stars_payments")
logger = logging.getLogger(__name__)


async def _render_payment_instructions(
    *,
    callback: CallbackQuery,
    state: FSMContext,
    plan: Plan,
    method_id: int,
    session: AsyncSession,
    renewal_membership_id: int | None = None,
) -> None:
    user = await get_or_create_user(session, callback.from_user)
    method = await get_payment_method(session, method_id)
    if method is None or not method.is_active:
        await callback.answer(t(user.preferred_language, "payment.method_unavailable"), show_alert=True)
        return
    await set_crm_status(session, user=user, status=CRMStatus.PAYMENT_PENDING, reason="payment_method_selected")
    await record_funnel_event(
        session,
        user=user,
        event_name="PAYMENT_METHOD_SELECTED",
        plan_id=plan.id,
        metadata={"payment_method_id": method.id, "provider": method.provider.value},
    )
    await record_funnel_event(
        session,
        user=user,
        event_name="BANK_DETAILS_VIEWED",
        plan_id=plan.id,
        metadata={"payment_method_id": method.id, "provider": method.provider.value},
    )

    custom_message = next(
        (
            item.message_template
            for item in plan.payment_messages
            if item.payment_method_id == method.id
        ),
        DEFAULT_PAYMENT_TEMPLATE,
    )
    rendered = render_template(
        custom_message,
        username=callback.from_user.username or callback.from_user.full_name,
        plan_name=plan.name,
        price=money(plan.price, plan.currency),
        duration=plan.duration_days,
        payment_method=method.name,
        instructions=method.instructions,
    )

    await state.set_state(PurchaseStates.waiting_for_proof)
    await state.update_data(
        plan_id=plan.id,
        payment_method_id=method.id,
        request_kind="renewal" if renewal_membership_id else "purchase",
        renewal_membership_id=renewal_membership_id,
    )
    await callback.message.edit_text(
        f"{h(rendered)}",
        reply_markup=cancel_purchase_keyboard(user.preferred_language),
        disable_web_page_preview=True,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("paymethod:"))
async def cb_select_payment_method(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
) -> None:
    _, plan_id_raw, method_id_raw = callback.data.split(":")
    plan = await get_plan(session, int(plan_id_raw))
    if plan is None or not plan.is_active:
        user = await get_or_create_user(session, callback.from_user)
        await callback.answer(t(user.preferred_language, "plan.unavailable"), show_alert=True)
        return
    if is_black_friday(plan):
        user = await get_or_create_user(session, callback.from_user)
        try:
            await check_offer(session, user.id, plan)
        except ValueError as exc:
            await callback.answer(str(exc), show_alert=True)
            return
    method = _active_plan_method(plan, int(method_id_raw))
    if method is None:
        user = await get_or_create_user(session, callback.from_user)
        await callback.answer(t(user.preferred_language, "payment.method_unavailable"), show_alert=True)
        return
    if method.provider == PaymentProvider.TELEGRAM_STARS:
        await _send_stars_invoice(
            callback=callback,
            state=state,
            session=session,
            settings=settings,
            plan=plan,
            method=method,
        )
        return
    await _render_payment_instructions(
        callback=callback,
        state=state,
        plan=plan,
        method_id=int(method_id_raw),
        session=session,
    )


@router.callback_query(F.data.startswith("renew:membership:"))
async def cb_renew_membership(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
) -> None:
    membership_id = int(callback.data.split(":")[-1])
    membership = await session.scalar(
        select(Membership)
        .options(
            selectinload(Membership.user),
            selectinload(Membership.plan).selectinload(Plan.payment_methods),
        )
        .where(Membership.id == membership_id)
    )
    if membership is None or membership.user.telegram_id != callback.from_user.id:
        await callback.answer("Membresia no encontrada.", show_alert=True)
        return
    await _show_renewal(callback, membership, await renewal_plan(session, membership.plan), settings)


async def _show_renewal(
    callback: CallbackQuery, membership: Membership, target: Plan | None, settings: Settings,
) -> None:
    if target is None:
        await callback.answer(t(membership.user.preferred_language, "plan.unavailable"), show_alert=True)
        return
    methods = available_methods(target, settings)
    if not methods:
        await callback.answer(t(membership.user.preferred_language, "plan.no_methods"), show_alert=True)
        return
    await callback.message.edit_text(
        renewal_text(membership.plan, target, membership.user.preferred_language),
        reply_markup=renewal_payment_methods_keyboard(
            membership_id=membership.id,
            plan_id=target.id,
            methods=methods,
            language=membership.user.preferred_language,
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("renewmethod:"))
async def cb_select_renewal_payment_method(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
) -> None:
    _, membership_id_raw, plan_id_raw, method_id_raw = callback.data.split(":")
    membership = await session.scalar(
        select(Membership)
        .options(
            selectinload(Membership.user),
            selectinload(Membership.plan).selectinload(Plan.payment_methods),
            selectinload(Membership.plan).selectinload(Plan.payment_messages),
        )
        .where(Membership.id == int(membership_id_raw))
    )
    if membership is None or membership.user.telegram_id != callback.from_user.id:
        await callback.answer("Membresia no encontrada.", show_alert=True)
        return
    target = await renewal_plan(session, membership.plan)
    if target is None or target.id != int(plan_id_raw):
        # Never charge the regular price from an old promotional button.
        await _show_renewal(callback, membership, target, settings)
        return
    method = _active_plan_method(target, int(method_id_raw))
    if method is None:
        await callback.answer(t(membership.user.preferred_language, "payment.method_unavailable"), show_alert=True)
        return
    if method.provider == PaymentProvider.TELEGRAM_STARS:
        await _send_stars_invoice(
            callback=callback,
            state=state,
            session=session,
            settings=settings,
            plan=target,
            method=method,
            renewal_membership_id=membership.id,
        )
        return
    await _render_payment_instructions(
        callback=callback,
        state=state,
        plan=target,
        method_id=int(method_id_raw),
        session=session,
        renewal_membership_id=membership.id,
    )


@router.callback_query(F.data == "purchase:cancel")
async def cb_cancel_purchase(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
) -> None:
    user = await get_or_create_user(session, callback.from_user)
    await state.clear()
    await callback.message.edit_text(
        t(user.preferred_language, "purchase.cancelled"),
        reply_markup=main_menu_keyboard(settings.mini_app_client_url, user.preferred_language),
    )
    await callback.answer()


@router.message(PurchaseStates.waiting_for_proof, F.photo | F.document)
async def receive_payment_proof(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
) -> None:
    data = await state.get_data()
    plan = await get_plan(session, int(data["plan_id"]))
    method = await get_payment_method(session, int(data["payment_method_id"]))
    user = await get_or_create_user(session, message.from_user)

    if plan is None or not plan.is_active or method is None or not _active_plan_method(plan, method.id):
        await message.answer("La compra ya no esta disponible. Inicia de nuevo desde /plans.")
        await state.clear()
        return

    if message.photo:
        photo = message.photo[-1]
        proof_kind = ProofKind.PHOTO
        file_id = photo.file_id
        unique_id = photo.file_unique_id
    elif message.document:
        proof_kind = ProofKind.DOCUMENT
        file_id = message.document.file_id
        unique_id = message.document.file_unique_id
    else:
        await message.answer("Envia una imagen o documento como comprobante.")
        return

    try:
        metadata_json = {
            "request_kind": data.get("request_kind", "purchase"),
        }
        if data.get("renewal_membership_id"):
            metadata_json["renewal_membership_id"] = int(data["renewal_membership_id"])
        request = await PaymentService(session).create_manual_payment(
            bot=message.bot,
            settings=settings,
            user=user,
            plan=plan,
            payment_method=method,
            proof_kind=proof_kind,
            proof_file_id=file_id,
            proof_file_unique_id=unique_id,
            proof_message_id=message.message_id,
            metadata_json=metadata_json,
        )
    except (TelegramAPIError, ValueError) as exc:
        await message.answer(
            str(exc),
            reply_markup=main_menu_keyboard(settings.mini_app_client_url, user.preferred_language),
        )
        await state.clear()
        return

    request = await get_payment_request(session, request.id)
    await notify_admins_about_payment(
        bot=message.bot,
        session=session,
        request=request,
        settings=settings,
    )
    await message.answer(
        t(user.preferred_language, "purchase.proof_received"),
        reply_markup=main_menu_keyboard(settings.mini_app_client_url, user.preferred_language),
    )
    await state.clear()


@router.message(PurchaseStates.waiting_for_proof)
async def receive_invalid_payment_proof(message: Message, session: AsyncSession) -> None:
    user = await get_or_create_user(session, message.from_user)
    await message.answer(
        t(user.preferred_language, "purchase.proof_invalid"),
        reply_markup=cancel_purchase_keyboard(user.preferred_language),
    )


async def _send_stars_invoice(
    *,
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
    plan: Plan,
    method,
    renewal_membership_id: int | None = None,
) -> None:
    user = await get_or_create_user(session, callback.from_user)
    metadata_json = {"request_kind": "renewal" if renewal_membership_id else "purchase"}
    if renewal_membership_id:
        metadata_json["renewal_membership_id"] = renewal_membership_id
    try:
        request, _, prices = await PaymentService(session).create_stars_invoice(
            settings=settings,
            user=user,
            plan=plan,
            payment_method=method,
            metadata_json=metadata_json,
        )
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    # Telegram can send a checkout update as soon as the invoice is visible.
    await session.commit()
    try:
        await callback.bot.send_invoice(
            chat_id=callback.from_user.id,
            title=prices[0].label,
            description=(plan.description or "").strip()[:255] or f"Acceso premium por {plan.duration_days} días",
            payload=request.invoice_payload,
            provider_token="",
            currency="XTR",
            prices=prices,
        )
    except TelegramAPIError as exc:
        logger.warning("Could not send Stars invoice for payment %s: %s", request.id, exc)
        await callback.answer(t(user.preferred_language, "stars.invoice_failed"), show_alert=True)
        return

    await state.clear()
    await callback.answer()
    usd_amount = request.metadata_json.get("usd_amount", "-")
    source_amount = request.metadata_json.get("source_amount", str(plan.price))
    source_currency = request.metadata_json.get("source_currency", plan.currency)
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(
                f"{t(user.preferred_language, 'stars.title')}\n\n"
                f"{t(user.preferred_language, 'stars.original_price')}: <b>{h(source_amount)} {h(source_currency)}</b>\n"
                f"{t(user.preferred_language, 'stars.usd_equivalent')}: <b>{h(usd_amount)} USD</b>\n"
                f"{t(user.preferred_language, 'stars.total')}: <b>{prices[0].amount} XTR</b>\n\n"
                f"{t(user.preferred_language, 'stars.sent')}",
                reply_markup=main_menu_keyboard(settings.mini_app_client_url, user.preferred_language),
            )
        except TelegramAPIError as exc:
            logger.info("Could not update the menu for Stars payment %s: %s", request.id, exc)


def _active_plan_method(plan: Plan, method_id: int):
    return next((method for method in plan.payment_methods if method.id == method_id and method.is_active), None)


@stars_router.pre_checkout_query()
async def pre_checkout_stars(query: PreCheckoutQuery, session: AsyncSession) -> None:
    ok = await PaymentService(session).approve_pre_checkout(
        payload=query.invoice_payload,
        payer_telegram_id=query.from_user.id,
        currency=query.currency,
        total_amount=query.total_amount,
    )
    await query.answer(ok=ok, error_message=None if ok else "No se pudo validar la factura. Solicita una nueva desde el bot.")


@stars_router.message(F.successful_payment)
async def successful_stars_payment(
    message: Message,
    session: AsyncSession,
    settings: Settings,
) -> None:
    if message.from_user is None or message.successful_payment is None or message.successful_payment.currency != "XTR":
        return
    payment_service = PaymentService(session)
    request = await payment_service.process_successful_stars_payment(
        successful_payment=message.successful_payment,
        payer_telegram_id=message.from_user.id,
    )
    if request is None:
        await message.answer("Pago recibido, pero no encontre la factura interna. Contacta soporte.")
        return
    if request.membership is not None:
        return
    membership, links = await payment_service.fulfill_approved_payment(
        bot=message.bot,
        settings=settings,
        request=request,
        approved_by=None,
    )
    await session.commit()
    try:
        await send_access_links(
            bot=message.bot,
            user_telegram_id=request.user.telegram_id,
            membership=membership,
            links=links,
            settings=settings,
        )
    except TelegramAPIError as exc:
        await log_event(
            session,
            LogAction.ERROR,
            "Pago Stars confirmado, pero fallo el envio de links",
            target_user_id=request.user_id,
            severity="ERROR",
            details={"payment_request_id": request.id, "error": str(exc)},
        )
        await message.answer(
            "Pago confirmado, pero no pude enviarte los enlaces automaticamente. Soporte revisara tu caso."
        )


@stars_router.message(F.refunded_payment)
async def refunded_stars_payment(message: Message, session: AsyncSession) -> None:
    refunded = getattr(message, "refunded_payment", None)
    if refunded is None or getattr(refunded, "currency", None) != "XTR":
        return
    await PaymentService(session).refund_stars_payment(
        telegram_payment_charge_id=refunded.telegram_payment_charge_id,
    )


@router.message(F.text == "/paysupport")
async def cmd_pay_support(message: Message) -> None:
    await message.answer(
        "<b>Soporte de pagos</b>\n\n"
        "Si pagaste por transferencia o PayPal, envia una imagen o documento del comprobante "
        "dentro del flujo de compra. Si pagaste con Telegram Stars, espera la confirmacion nativa "
        "de Telegram o escribe tu caso para que soporte lo revise."
    )
