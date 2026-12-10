from __future__ import annotations

import logging
import mimetypes
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import UUID

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiohttp import web
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.config.settings import Settings
from app.keyboards.user import payment_methods_keyboard, renewal_payment_methods_keyboard
from app.models.enums import DeliveryStatus, LogAction, MembershipStatus, PaymentProvider, PaymentRequestStatus, Role, UserStatus
from app.models.generated_invite_link import GeneratedInviteLink
from app.models.membership import Membership
from app.models.messaging import InboxMessage
from app.models.payment_request import PaymentRequest
from app.models.plan import Plan
from app.models.support import SupportThread
from app.models.user import User
from app.services.admins import get_role, permissions_for
from app.services.currency import plan_price_to_stars
from app.services.locks import payment_lock
from app.services.logs import log_event
from app.services.memberships import get_active_memberships
from app.services.messaging import MessagingService
from app.services.notifications import send_access_links, send_payment_rejected
from app.services.payment_service import PaymentService
from app.services.payment_methods import list_payment_methods
from app.services.payments import (
    get_payment_request,
    get_payment_request_for_update,
)
from app.services.plans import get_plan, list_plans, set_plan_payment_method_enabled, update_plan_description
from app.services.runtime_settings import update_runtime_setting
from app.services.stats import get_overview
from app.services.support import forward_webapp_text_to_admins
from app.services.users import get_user_by_telegram_id, set_preferred_language
from app.utils.i18n import LANGUAGE_LABELS, t
from app.utils.telegram_webapp import parse_webapp_user
from app.utils.text import h, money
from app.utils.time import human_datetime, remaining_days, utc_now


logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).with_name("static")

BOT_KEY: web.AppKey[Bot] = web.AppKey("bot", Bot)
SETTINGS_KEY: web.AppKey[Settings] = web.AppKey("settings", Settings)
SESSION_FACTORY_KEY: web.AppKey[async_sessionmaker[AsyncSession]] = web.AppKey(
    "session_factory",
    async_sessionmaker,
)
BOT_USERNAME_KEY: web.AppKey[str] = web.AppKey("bot_username", str)


@dataclass(frozen=True)
class WebServer:
    runner: web.AppRunner
    host: str
    port: int

    async def stop(self) -> None:
        await self.runner.cleanup()


@web.middleware
async def error_middleware(request: web.Request, handler):
    try:
        response = await handler(request)
    except web.HTTPException:
        raise
    except ValueError as exc:
        response = web.json_response({"ok": False, "error": str(exc)}, status=400)
    except PermissionError as exc:
        response = web.json_response({"ok": False, "error": str(exc)}, status=403)
    except TelegramAPIError:
        logger.warning("Telegram action unavailable | path=%s", request.path)
        response = web.json_response(
            {"ok": False, "error": "Telegram no pudo completar la acción. Comprueba el chat del bot antes de reintentar."},
            status=502,
        )
    except Exception:
        logger.exception("Unhandled Mini App request error | path=%s", request.path)
        response = web.json_response(
            {"ok": False, "error": "No se pudo completar la operacion."},
            status=500,
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "private, no-store"
    elif request.path in ("/admin", "/miniapp") or request.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-cache"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' https://telegram.org; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        "connect-src 'self'; frame-src blob:; object-src 'none'; "
        "frame-ancestors https://web.telegram.org https://*.telegram.org"
    )
    return response


async def start_web_server(
    *,
    bot: Bot,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    bot_username: str,
) -> WebServer:
    application = create_web_application(
        bot=bot,
        settings=settings,
        session_factory=session_factory,
        bot_username=bot_username,
    )
    runner = web.AppRunner(application, access_log=logger)
    await runner.setup()
    site = web.TCPSite(runner, host=settings.web_host, port=settings.port)
    await site.start()
    logger.info("Mini App HTTP server started | host=%s port=%s", settings.web_host, settings.port)
    return WebServer(runner=runner, host=settings.web_host, port=settings.port)


def create_web_application(
    *,
    bot: Bot,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    bot_username: str,
) -> web.Application:
    application = web.Application(
        middlewares=[error_middleware],
        client_max_size=settings.receipt_max_download_mb * 1024 * 1024,
    )
    application[BOT_KEY] = bot
    application[SETTINGS_KEY] = settings
    application[SESSION_FACTORY_KEY] = session_factory
    application[BOT_USERNAME_KEY] = bot_username
    from lina_studio.core import install as install_lina_studio
    install_lina_studio(application, session_factory, bot, settings, bot_username)
    application.router.add_get("/", root_redirect)
    application.router.add_get("/open-bot", open_bot)
    application.router.add_get("/health", health)
    application.router.add_get("/miniapp", client_page)
    application.router.add_get("/admin", admin_page)
    application.router.add_get("/api/client/dashboard", client_dashboard)
    application.router.add_post("/api/client/language", client_language)
    application.router.add_post("/api/client/support", client_support)
    application.router.add_post("/api/client/plans/{plan_id:\\d+}/buy", client_buy_plan)
    application.router.add_post(
        "/api/client/memberships/{membership_id:\\d+}/renew",
        client_renew_membership,
    )
    application.router.add_get("/api/admin/dashboard", admin_dashboard)
    application.router.add_get("/api/admin/payments", admin_payment_queue)
    application.router.add_get("/api/admin/inbox", admin_inbox)
    application.router.add_get(r"/api/admin/inbox/{thread_id:\d+}", admin_thread)
    application.router.add_post(r"/api/admin/inbox/{thread_id:\d+}/resolve", admin_resolve_thread)
    application.router.add_post(r"/api/admin/inbox/{thread_id:\d+}/reply", admin_reply_thread)
    application.router.add_post(
        "/api/admin/payments/{request_id:\\d+}/approve",
        admin_approve_payment,
    )
    application.router.add_get(
        "/api/admin/payments/{request_id:\\d+}/proof",
        admin_payment_proof,
    )
    application.router.add_post(
        "/api/admin/payments/{request_id:\\d+}/reject",
        admin_reject_payment,
    )
    application.router.add_post(
        "/api/admin/plans/{plan_id:\\d+}/methods/{method_id:\\d+}/toggle",
        admin_toggle_plan_method,
    )
    application.router.add_patch("/api/admin/plans/{plan_id:\\d+}/description", admin_edit_plan_description)
    application.router.add_patch(r"/api/admin/plans/{plan_id:\d+}/active", admin_plan_active)
    application.router.add_post("/api/admin/settings/{key}", admin_update_setting)
    application.router.add_static("/assets", STATIC_DIR, append_version=True)
    return application


async def root_redirect(_: web.Request) -> web.Response:
    raise web.HTTPFound("/miniapp")


async def open_bot(request: web.Request) -> web.Response:
    raise web.HTTPFound("https://t.me/" + request.app[BOT_USERNAME_KEY].lstrip("@"))


async def health(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        await session.scalar(text("select 1"))
    return web.json_response(
        {
            "ok": True,
            "service": "telegram-memberships-saas",
            "database": "ok",
            "telegram": "ok",
            "bot": f"@{request.app[BOT_USERNAME_KEY]}",
        }
    )


async def client_page(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "client.html")


async def admin_page(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "admin.html")


async def client_dashboard(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        user = await _authenticated_user(request, session)
        settings = request.app[SETTINGS_KEY]
        plans = await list_plans(session, only_active=True)
        memberships = await get_active_memberships(session, user.id)
        links = await _current_links(session, memberships, user.id)
        recent_payments = await session.scalars(
            select(PaymentRequest).where(PaymentRequest.user_id == user.id)
            .order_by(PaymentRequest.submitted_at.desc(), PaymentRequest.id.desc()).limit(10)
        )
        role = await get_role(session, user.telegram_id, settings)
        return web.json_response(
            {
                "ok": True,
                "brand": settings.public_brand_name,
                "botUsername": request.app[BOT_USERNAME_KEY],
                "user": _user_payload(user),
                "adminAvailable": role is not None,
                "supportUrl": settings.support_url or "",
                "faqUrl": settings.faq_url or "",
                "languages": [
                    {"code": code, "label": LANGUAGE_LABELS.get(code, code.upper())}
                    for code in settings.supported_languages
                ],
                "plans": [_plan_payload(plan, settings) for plan in plans],
                "memberships": [_membership_payload(item, settings, links.get(item.id, [])) for item in memberships],
                "payments": [_payment_summary(item, settings) for item in recent_payments],
            }
        )


async def client_language(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        user = await _authenticated_user(request, session)
        payload = await _json_object(request)
        settings = request.app[SETTINGS_KEY]
        language = str(payload.get("language", "")).lower().strip()
        if language not in settings.supported_languages:
            raise ValueError("Idioma no disponible.")
        await set_preferred_language(
            session,
            user=user,
            language=language,
            supported_languages=settings.supported_languages,
        )
        await session.commit()
    return web.json_response({"ok": True, "language": language})


async def client_support(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        user = await _authenticated_user(request, session)
        payload = await _json_object(request)
        body = payload.get("message")
        if not isinstance(body, str) or not 2 <= len(body.strip()) <= 3000:
            raise ValueError("El mensaje debe tener entre 2 y 3000 caracteres.")
        sent = await forward_webapp_text_to_admins(
            bot=request.app[BOT_KEY],
            session=session,
            settings=request.app[SETTINGS_KEY],
            user=user,
            text=body.strip(),
        )
        await session.commit()
    # The request is in the support inbox even when a Telegram notification cannot be delivered.
    return web.json_response({"ok": True, "sent": sent})


async def client_buy_plan(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        user = await _authenticated_user(request, session)
        plan = await get_plan(session, int(request.match_info["plan_id"]))
        if plan is None or not plan.is_active:
            raise ValueError("Plan no disponible.")
        methods = _available_methods(plan, request.app[SETTINGS_KEY])
        if not methods:
            raise ValueError("El plan no tiene metodos de pago activos.")
        await request.app[BOT_KEY].send_message(
            user.telegram_id,
            f"<b>{h(plan.name)}</b>\n\n"
            f"Precio: <b>{money(plan.price, plan.currency)}</b>\n"
            f"Duracion: <b>{plan.duration_days} dias</b>\n\n"
            f"{t(user.preferred_language, 'plan.select_payment', plan=h(plan.name))}",
            reply_markup=payment_methods_keyboard(plan.id, methods, user.preferred_language),
        )
    return web.json_response({"ok": True, "message": "Opciones enviadas al chat."})


async def client_renew_membership(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        user = await _authenticated_user(request, session)
        membership = await session.scalar(
            select(Membership)
            .options(selectinload(Membership.plan).selectinload(Plan.payment_methods))
            .where(
                Membership.id == int(request.match_info["membership_id"]),
                Membership.user_id == user.id,
            )
        )
        if membership is None:
            raise ValueError("Membresia no encontrada.")
        if (membership.status != MembershipStatus.ACTIVE or membership.expires_at <= utc_now()
                or not membership.plan.is_active):
            raise ValueError("Esta membresía ya no se puede renovar aquí. Consulta los planes disponibles.")
        methods = _available_methods(membership.plan, request.app[SETTINGS_KEY])
        if not methods:
            raise ValueError("El plan no tiene metodos de pago activos.")
        await request.app[BOT_KEY].send_message(
            user.telegram_id,
            t(user.preferred_language, "renew.title", plan=h(membership.plan.name))
            + "\n\n"
            + t(user.preferred_language, "renew.select_payment"),
            reply_markup=renewal_payment_methods_keyboard(
                membership_id=membership.id,
                plan_id=membership.plan.id,
                methods=methods,
                language=user.preferred_language,
            ),
        )
    return web.json_response({"ok": True, "message": "Renovacion enviada al chat."})


async def admin_dashboard(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        user, role = await _authenticated_admin(request, session)
        settings = request.app[SETTINGS_KEY]
        rights = permissions_for(role)
        stats = await get_overview(session, settings) if rights.view_stats else {}
        pending = await session.scalars(_pending_query().limit(10)) if rights.review_payments else []
        plans = await list_plans(session) if rights.manage_catalog else []
        payment_methods = await list_payment_methods(session) if rights.manage_catalog else []
        support_open = await session.scalar(
            select(func.count(SupportThread.id)).where(SupportThread.status != "RESOLVED")
        ) if rights.support else 0
        return web.json_response(
            {
                "ok": True,
                "brand": settings.public_brand_name,
                "botUsername": request.app[BOT_USERNAME_KEY],
                "user": _user_payload(user),
                "role": role.value,
                "permissions": rights.__dict__,
                "supportOpen": support_open,
                "stats": {key: _json_value(value) for key, value in stats.items()},
                "pending": [_payment_payload(item, settings) for item in pending],
                "plans": [
                    _plan_payload(
                        plan,
                        settings,
                        include_inactive=True,
                        all_methods=payment_methods,
                    )
                    for plan in plans
                ],
                "settings": {
                    "brand": settings.public_brand_name,
                    "support_url": settings.support_url or "",
                    "faq_url": settings.faq_url or "",
                    "default_language": settings.default_language,
                    "supportedLanguages": list(settings.supported_languages),
                    "stars_per_usd": str(settings.effective_stars_per_usd),
                    "currency_rates": ",".join(
                        f"{code}={rate}" for code, rate in sorted(settings.currency_usd_rates.items())
                    ),
                    "scheduler": settings.scheduler_enabled,
                } if rights.manage_settings else {},
            }
        )


def _offset(request: web.Request) -> int:
    raw = request.query.get("offset", "0")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 8:
        raise ValueError("Página no válida.")
    return int(raw)


def _pending_query(search: str = ""):
    query = (select(PaymentRequest).join(PaymentRequest.user).join(PaymentRequest.plan)
             .options(selectinload(PaymentRequest.user))
             .where(PaymentRequest.status == PaymentRequestStatus.PENDING))
    if search:
        term = search.lstrip("@")
        fields = [field.icontains(term, autoescape=True) for field in
                  (User.username, User.first_name, User.last_name, Plan.name)]
        number = search.lstrip("#")
        if number.isascii() and number.isdigit() and len(number) <= 18:
            fields.append(User.telegram_id == int(number))
            if int(number) <= 2**31 - 1:
                fields.append(PaymentRequest.id == int(number))
        query = query.where(or_(*fields))
    return query.order_by(PaymentRequest.submitted_at, PaymentRequest.id)


async def admin_payment_queue(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        await _authenticated_admin(request, session, permission="review_payments")
        search = request.query.get("q", "").strip()
        if len(search) > 120:
            raise ValueError("La búsqueda admite hasta 120 caracteres.")
        query = _pending_query(search)
        offset = _offset(request)
        total = await session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
        payments = await session.scalars(query.offset(offset).limit(20))
        return web.json_response({
            "ok": True, "total": total, "nextOffset": offset + 20 if offset + 20 < total else None,
            "items": [_payment_payload(payment, request.app[SETTINGS_KEY]) for payment in payments],
        })


def _thread_payload(thread: SupportThread, settings: Settings) -> dict[str, Any]:
    return {
        "id": thread.id, "user": thread.user.display_name, "status": thread.status,
        "unread": thread.unread_admin_count, "updatedLabel": human_datetime(thread.last_message_at, settings.app_timezone),
    }


async def admin_inbox(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        await _authenticated_admin(request, session, permission="support")
        offset = _offset(request)
        opened = SupportThread.status != "RESOLVED"
        total = await session.scalar(select(func.count(SupportThread.id)).where(opened))
        items = await session.scalars(
            select(SupportThread).where(opened)
            .order_by(SupportThread.last_message_at.desc().nulls_last(), SupportThread.id.desc()).offset(offset).limit(20)
        )
        return web.json_response({
            "ok": True, "total": total, "nextOffset": offset + 20 if offset + 20 < total else None,
            "items": [_thread_payload(item, request.app[SETTINGS_KEY]) for item in items],
        })


async def admin_thread(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        await _authenticated_admin(request, session, permission="support")
        thread = await session.get(SupportThread, int(request.match_info["thread_id"]))
        if thread is None:
            raise ValueError("Conversación no disponible.")
        messages = (await session.scalars(
            select(InboxMessage).where(InboxMessage.support_thread_id == thread.id)
            .order_by(InboxMessage.id.desc()).limit(20)
        )).all()
        settings = request.app[SETTINGS_KEY]
        detail = _thread_payload(thread, settings)
        detail["lastMessageId"] = messages[0].id if messages else 0
        return web.json_response({
            "ok": True, "thread": detail,
            "messages": [{
                "direction": "IN" if item.direction == "USER_TO_ADMIN" else "OUT",
                "type": item.content_type, "text": item.text or "",
                "delivery": (item.metadata_json or {}).get("delivery"),
                "dateLabel": human_datetime(item.sent_at or item.created_at, settings.app_timezone),
            } for item in reversed(messages)],
        })


async def admin_resolve_thread(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        user, _ = await _authenticated_admin(request, session, permission="support")
        payload = await _json_object(request)
        revision = payload.get("lastMessageId")
        if type(revision) is not int or revision < 0:
            raise ValueError("Primero abre la conversación.")
        thread = await session.scalar(select(SupportThread).where(
            SupportThread.id == int(request.match_info["thread_id"])).with_for_update())
        if thread is None:
            raise ValueError("Conversación no disponible.")
        latest = await session.scalar(select(func.max(InboxMessage.id)).where(InboxMessage.support_thread_id == thread.id))
        if (latest or 0) != revision:
            return web.json_response({"ok": False, "error": "Hay mensajes nuevos. Abre la conversación antes de resolverla."}, status=409)
        if thread.status != "RESOLVED":
            thread.status = "RESOLVED"
            thread.resolved_at = utc_now()
            thread.unread_admin_count = 0
            thread.assigned_admin_user_id = user.id
            await log_event(session, LogAction.INBOX_RESOLVED, f"Conversación resuelta: {thread.id}",
                            actor_user_id=user.id, target_user_id=thread.user_id)
            await session.commit()
    return web.json_response({"ok": True, "status": "RESOLVED"})


async def admin_reply_thread(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        actor, _ = await _authenticated_admin(request, session, permission="support")
        payload = await _json_object(request)
        message = payload.get("message")
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 3000:
            raise ValueError("La respuesta debe tener entre 1 y 3000 caracteres.")
        message = message.strip()
        try:
            attempt = str(UUID(str(payload.get("requestId"))))
        except ValueError:
            raise ValueError("No se pudo identificar este intento de envío.") from None
        thread_id = int(request.match_info["thread_id"])
        thread = await session.scalar(select(SupportThread).where(SupportThread.id == thread_id).with_for_update())
        if thread is None:
            raise ValueError("Conversación no disponible.")
        prior = await session.scalar(select(InboxMessage).where(
            InboxMessage.support_thread_id == thread_id, InboxMessage.admin_user_id == actor.id,
            InboxMessage.metadata_json["replyKey"].as_string() == attempt))
        if prior:
            if prior.text != message:
                raise ValueError("Este intento de envío corresponde a otro texto.")
            return web.json_response({"ok": True, "delivery": prior.metadata_json["delivery"]})
        latest = await session.scalar(select(func.max(InboxMessage.id)).where(InboxMessage.support_thread_id == thread_id))
        revision = payload.get("lastMessageId")
        if thread.status == "RESOLVED" or type(revision) is not int or revision != (latest or 0):
            return web.json_response({"ok": False, "error": "La conversación cambió. Actualízala antes de responder."}, status=409)
        record = InboxMessage(
            support_thread_id=thread.id, user_id=thread.user_id, admin_user_id=actor.id, direction="ADMIN_TO_USER",
            telegram_chat_id=thread.user.chat_id or thread.user.telegram_id, content_type="text", text=message,
            metadata_json={"replyKey": attempt, "delivery": DeliveryStatus.PENDING.value},
        )
        session.add(record)
        # Telegram has no idempotency key for sendMessage. Persist the attempt before making the external call.
        await session.commit()
        outbound = await MessagingService(session).send_text_to_user(
            bot=request.app[BOT_KEY], target=thread.user, text=message, actor=actor, source="SUPPORT_MINI_APP",
            metadata={"thread_id": thread_id, "inbox_message_id": record.id}, plain_text=True,
        )
        record.metadata_json = {**record.metadata_json, "delivery": outbound.status.value, "outbound_message_id": outbound.id}
        if outbound.status == DeliveryStatus.SENT:
            record.sent_at = outbound.sent_at
            record.telegram_message_id = outbound.telegram_message_id
            # A newer incoming message must stay unread when delivery finishes.
            thread = await session.scalar(select(SupportThread).where(SupportThread.id == thread_id)
                                          .execution_options(populate_existing=True).with_for_update())
            latest = await session.scalar(select(func.max(InboxMessage.id)).where(InboxMessage.support_thread_id == thread_id))
            if latest == record.id:
                thread.unread_admin_count = 0
                thread.last_message_at = outbound.sent_at
                thread.assigned_admin_user_id = actor.id
            thread.unread_user_count += 1
            await log_event(session, LogAction.SUPPORT_REPLY, f"Respuesta enviada desde Mini App: {thread_id}",
                            actor_user_id=actor.id, target_user_id=thread.user_id)
        await session.commit()
    return web.json_response({"ok": True, "delivery": outbound.status.value})


async def admin_approve_payment(request: web.Request) -> web.Response:
    request_id = int(request.match_info["request_id"])
    notified = True
    async with payment_lock(request_id):
        async with request.app[SESSION_FACTORY_KEY]() as session:
            admin_user, _ = await _authenticated_admin(request, session, permission="review_payments")
            payment = await get_payment_request_for_update(session, request_id)
            if payment is None:
                raise ValueError("Solicitud no encontrada.")
            membership, links = await PaymentService(session).approve_manual_payment(
                bot=request.app[BOT_KEY],
                settings=request.app[SETTINGS_KEY],
                request=payment,
                admin_user=admin_user,
            )
            await session.commit()
            try:
                await send_access_links(
                    bot=request.app[BOT_KEY],
                    user_telegram_id=payment.user.telegram_id,
                    membership=membership,
                    links=links,
                    settings=request.app[SETTINGS_KEY],
                )
            except TelegramAPIError:
                notified = False
                logger.exception("Payment %s approved but access message failed", request_id)
    return web.json_response({"ok": True, "status": "APPROVED", "notified": notified})


async def admin_payment_proof(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        await _authenticated_admin(request, session, permission="review_payments")
        payment = await get_payment_request(session, int(request.match_info["request_id"]))
        if payment is None or not payment.proof_file_id:
            raise web.HTTPNotFound(text="Comprobante no encontrado.")
        telegram_file = await request.app[BOT_KEY].get_file(payment.proof_file_id)
        if not telegram_file.file_path:
            raise web.HTTPNotFound(text="Archivo no disponible.")
        downloaded = await request.app[BOT_KEY].download_file(telegram_file.file_path)
        content = downloaded.read()
        filename = Path(telegram_file.file_path).name or f"comprobante-{payment.id}"
        guessed = mimetypes.guess_type(filename)[0]
        content_type = guessed if guessed in {"image/jpeg", "image/png", "image/webp", "application/pdf"} else "application/octet-stream"
        return web.Response(
            body=content,
            content_type=content_type,
            headers={"Content-Disposition": f'inline; filename="{filename}"'},
        )


async def admin_reject_payment(request: web.Request) -> web.Response:
    request_id = int(request.match_info["request_id"])
    notified = True
    async with payment_lock(request_id):
        async with request.app[SESSION_FACTORY_KEY]() as session:
            admin_user, _ = await _authenticated_admin(request, session, permission="review_payments")
            payload = await _json_object(request)
            reason = payload.get("reason", "")
            if not isinstance(reason, str) or len(reason.strip()) > 500:
                raise ValueError("El motivo admite hasta 500 caracteres.")
            reason = reason.strip() or "Comprobante no aprobado."
            payment = await get_payment_request_for_update(session, request_id)
            if payment is None:
                raise ValueError("Solicitud no encontrada.")
            await PaymentService(session).reject_payment(
                request=payment,
                admin_user=admin_user,
                reason=reason,
            )
            await session.commit()
            try:
                await send_payment_rejected(
                    bot=request.app[BOT_KEY],
                    user_telegram_id=payment.user.telegram_id,
                    reason=reason,
                )
            except TelegramAPIError:
                notified = False
                logger.exception("Payment %s rejected but user notification failed", request_id)
    return web.json_response({"ok": True, "status": "REJECTED", "notified": notified})


async def admin_toggle_plan_method(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        admin_user, _ = await _authenticated_admin(request, session, permission="manage_catalog")
        plan_id = int(request.match_info["plan_id"])
        if await session.scalar(select(Plan.id).where(Plan.id == plan_id).with_for_update()) is None:
            raise ValueError("Plan no encontrado.")
        plan = await get_plan(session, plan_id)
        method_id = int(request.match_info["method_id"])
        current = any(method.id == method_id for method in plan.payment_methods)
        payload = await _json_object(request) if request.can_read_body else {}
        enabled = payload.get("enabled", not current)
        if type(enabled) is not bool:
            raise ValueError("Selecciona activar o desactivar el método.")
        if enabled != current:
            plan = await set_plan_payment_method_enabled(session, plan_id=plan.id, payment_method_id=method_id,
                                                         enabled=enabled, actor=admin_user)
        await session.commit()
    return web.json_response({"ok": True, "enabled": any(item.id == method_id for item in plan.payment_methods)})


async def admin_edit_plan_description(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        actor, _ = await _authenticated_admin(request, session, permission="manage_catalog")
        payload = await _json_object(request)
        if not isinstance(payload, dict) or not isinstance(payload.get("description"), str):
            raise ValueError("Envía la descripción como texto.")
        plan = await update_plan_description(
            session, int(request.match_info["plan_id"]), payload["description"], actor=actor
        )
        await session.commit()
        return web.json_response({"ok": True, "description": plan.description or ""})


async def admin_plan_active(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        actor, _ = await _authenticated_admin(request, session, permission="manage_catalog")
        active = (await _json_object(request)).get("active")
        if type(active) is not bool:
            raise ValueError("Indica si deseas publicar u ocultar el plan.")
        plan = await session.scalar(select(Plan).where(Plan.id == int(request.match_info["plan_id"])).with_for_update())
        if plan is None:
            raise ValueError("Plan no encontrado.")
        if plan.is_active != active:
            plan.is_active = active
            await log_event(session, LogAction.PLAN_UPDATED, f"Visibilidad actualizada: {plan.name}",
                            actor_user_id=actor.id, details={"plan_id": plan.id, "is_active": active})
            await session.commit()
    return web.json_response({"ok": True, "active": active})


async def admin_update_setting(request: web.Request) -> web.Response:
    async with request.app[SESSION_FACTORY_KEY]() as session:
        admin_user, role = await _authenticated_admin(request, session)
        if role != Role.OWNER:
            raise PermissionError("Solo OWNER puede editar configuraciones globales.")
        payload = await _json_object(request)
        if not isinstance(payload.get("value"), str):
            raise ValueError("Escribe un valor para el ajuste.")
        value = await update_runtime_setting(
            session,
            settings=request.app[SETTINGS_KEY],
            key=request.match_info["key"],
            raw_value=str(payload.get("value", "")),
            actor=admin_user,
        )
        await session.commit()
    return web.json_response({"ok": True, "value": _json_value(value)})


async def _authenticated_user(request: web.Request, session: AsyncSession) -> User:
    settings = request.app[SETTINGS_KEY]
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not init_data:
        raise PermissionError("Abre esta Mini App desde Telegram.")
    try:
        webapp_user = parse_webapp_user(init_data, settings.bot_token,
                                        max_age_seconds=settings.telegram_webapp_max_age_seconds)
    except (ValueError, KeyError, TypeError):
        raise PermissionError("La sesión de Telegram no es válida o caducó. Vuelve a abrir la aplicación desde el bot.") from None
    user = await get_user_by_telegram_id(session, webapp_user.id)
    if user is None:
        raise PermissionError("Primero inicia el bot con /start.")
    if user.status == UserStatus.BANNED and user.telegram_id not in settings.owner_ids:
        raise PermissionError("Tu acceso al bot está bloqueado.")
    return user


async def _authenticated_admin(
    request: web.Request,
    session: AsyncSession,
    *,
    permission: str | None = None,
) -> tuple[User, Role]:
    user = await _authenticated_user(request, session)
    role = await get_role(session, user.telegram_id, request.app[SETTINGS_KEY])
    if role is None:
        raise PermissionError("No tienes acceso al panel administrativo.")
    if permission and not getattr(permissions_for(role), permission):
        raise PermissionError("Tu rol no permite esta operacion.")
    return user, role


async def _json_object(request: web.Request) -> dict[str, Any]:
    payload = await request.json()
    if not isinstance(payload, dict):
        raise ValueError("Envía un formulario válido.")
    return payload


def _user_payload(user: User) -> dict[str, Any]:
    return {
        "id": user.telegram_id,
        "name": user.display_name,
        "username": user.username,
        "language": user.preferred_language,
    }


def _stars_quote(plan: Plan, settings: Settings):
    if settings.telegram_stars_enabled and any(
        item.is_active and item.provider == PaymentProvider.TELEGRAM_STARS for item in plan.payment_methods
    ):
        try:
            return plan_price_to_stars(plan, settings)
        except (ValueError, InvalidOperation):
            pass
    return None


def _available_methods(plan: Plan, settings: Settings) -> list:
    stars = _stars_quote(plan, settings)
    return [method for method in plan.payment_methods if
            method.is_active and (method.provider != PaymentProvider.TELEGRAM_STARS or stars is not None)]


def _plan_payload(
    plan: Plan,
    settings: Settings,
    *,
    include_inactive: bool = False,
    all_methods: list | None = None,
) -> dict[str, Any]:
    conversion = _stars_quote(plan, settings)
    available = _available_methods(plan, settings)
    stars = {
            "amount": conversion.stars_amount,
            "usd": str(conversion.usd_amount),
            "starsPerUsd": str(conversion.stars_per_usd),
        } if conversion else None
    payload = {
        "id": plan.id,
        "name": plan.name,
        "description": plan.description or "",
        "price": str(plan.price),
        "currency": plan.currency,
        "durationDays": plan.duration_days,
        "active": plan.is_active,
        "canBuy": bool(plan.is_active and available),
        "stars": stars,
        "accessCount": sum(chat.is_active for chat in (*plan.channels, *plan.groups)),
        "methods": [
            {
                "id": method.id,
                "name": method.name,
                "provider": method.provider.value,
                "active": method.is_active,
                "enabledForPlan": any(linked.id == method.id for linked in plan.payment_methods),
            }
            for method in (all_methods if all_methods is not None else available)
        ],
    }
    if include_inactive:
        payload["statusLabel"] = "Activo" if plan.is_active else "Inactivo"
    return payload


async def _current_links(session: AsyncSession, memberships: list[Membership], user_id: int) -> dict[int, list]:
    if not memberships:
        return {}
    links = await session.execute(
        select(GeneratedInviteLink.membership_id, GeneratedInviteLink.chat_title, GeneratedInviteLink.invite_link,
               GeneratedInviteLink.expire_at).join(Membership, Membership.id == GeneratedInviteLink.membership_id)
        .where(Membership.user_id == user_id, Membership.status == MembershipStatus.ACTIVE,
               Membership.expires_at > utc_now(), GeneratedInviteLink.membership_id.in_([item.id for item in memberships]),
               GeneratedInviteLink.expire_at > utc_now(), GeneratedInviteLink.revoked_at.is_(None),
               GeneratedInviteLink.is_used.is_(False), GeneratedInviteLink.join_confirmed.is_(False))
        .order_by(GeneratedInviteLink.chat_title, GeneratedInviteLink.id)
    )
    grouped: dict[int, list] = {}
    for membership_id, title, url, expires in links:
        grouped.setdefault(membership_id, []).append({"title": title, "url": url, "expiresAt": expires.isoformat()})
    return grouped


def _membership_payload(membership: Membership, settings: Settings, links: list) -> dict[str, Any]:
    return {
        "id": membership.id,
        "plan": membership.plan.name,
        "planId": membership.plan_id,
        "canRenew": bool(membership.plan.is_active and _available_methods(membership.plan, settings)),
        "links": links,
        "status": membership.status.value,
        "expiresAt": membership.expires_at.isoformat(),
        "expiresLabel": human_datetime(membership.expires_at, settings.app_timezone),
        "daysLeft": remaining_days(membership.expires_at),
    }


def _payment_summary(payment: PaymentRequest, settings: Settings) -> dict[str, Any]:
    return {
        "id": payment.id,
        "plan": payment.plan.name,
        "method": payment.payment_method.name,
        "amount": str(payment.amount),
        "currency": payment.currency,
        "submittedAt": payment.submitted_at.isoformat(),
        "submittedLabel": human_datetime(payment.submitted_at, settings.app_timezone),
        "kind": "Renovación" if (payment.metadata_json or {}).get("request_kind") == "renewal" else "Compra",
        "status": payment.status.value,
        "rejectionReason": payment.rejection_reason or "",
    }


def _payment_payload(payment: PaymentRequest, settings: Settings) -> dict[str, Any]:
    return {
        **_payment_summary(payment, settings), "user": payment.user.display_name, "telegramId": payment.user.telegram_id,
        "hasProof": bool(payment.proof_file_id), "receiptWarnings": payment.receipt_warning_count,
    }


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, list):
        return [[_json_value(item) for item in row] if isinstance(row, tuple) else _json_value(row) for row in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    return value
