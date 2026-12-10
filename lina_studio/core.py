from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from sqlalchemy import text

from app.models.enums import Role
from app.models.plan import Plan
from app.services.admins import get_role
from app.services.currency import plan_price_to_stars

PLAN_ID = 1
COOKIE = "lina_session"
CENT = Decimal(".01")
routes = []


class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


def require(condition, message, status=400):
    if not condition:
        raise Problem(status, message)


def website():
    address=(os.environ.get("LINA_PUBLIC_URL") or "https://lina-caloff-web.seenode.app").strip().rstrip("/")
    try:
        url=urlsplit(address)
        valid=(url.scheme=="https" and url.hostname and url.username is None and url.password is None
               and not url.path and not url.query and not url.fragment and (url.port is None or url.port>0))
    except ValueError:
        valid=False
    require(valid,"Configura LINA_PUBLIC_URL con el origen HTTPS de la web en Seenode.",503)
    return address


def endpoint(method, path, level="public"):
    def decorate(handler):
        routes.append((method, "/studio-api/" + path, level, handler))
        return handler
    return decorate


def json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(type(value).__name__)


def answer(data, status=200):
    return web.Response(text=json.dumps(data, default=json_value, ensure_ascii=False), status=status,
                        content_type="application/json", headers={"Cache-Control": "private, no-store"})


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


async def run(db, sql, **params):
    return await db.execute(text(sql), params)


async def row(db, sql, **params):
    result = (await run(db, sql, **params)).mappings().first()
    return dict(result) if result else None


async def rows(db, sql, **params):
    return [dict(item) for item in (await run(db, sql, **params)).mappings()]


async def scalar(db, sql, **params):
    return (await run(db, sql, **params)).scalar()


def string(data, key, limit, minimum=1, strip=True):
    value = data.get(key, "")
    require(isinstance(value, str), "Campo inválido.")
    if strip:
        value = value.strip()
    require(minimum <= len(value) <= limit, f"Revisa el campo «{key}» (hasta {limit} caracteres).")
    return value


async def payload(request,maximum=16000):
    require(request.content_type == "application/json", "Se esperaba JSON.", 415)
    require(request.content_length is None or request.content_length <= maximum, "Texto demasiado largo.", 413)
    raw = bytearray()
    async for chunk in request.content.iter_chunked(4096):
        raw.extend(chunk)
        require(len(raw) <= maximum, "Texto demasiado largo.", 413)
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        raise Problem(400, "Los datos enviados son inválidos.")
    require(isinstance(value, dict), "Formulario inválido.")
    return value


# Only memberships with the same VIP destinations as the regular monthly plan qualify.
TG_EXPIRY = """
 SELECT max(m.expires_at) FROM memberships m JOIN users u ON u.id=m.user_id
 WHERE u.telegram_id=a.telegram_id AND u.status='ACTIVE' AND m.starts_at<=now() AND m.expires_at>now()
 AND m.status IN ('ACTIVE','EXPIRING') AND (m.plan_id=1
 OR EXISTS(SELECT 1 FROM plan_channels p JOIN plan_channels vip USING(channel_id) WHERE p.plan_id=m.plan_id AND vip.plan_id=1)
 OR EXISTS(SELECT 1 FROM plan_groups p JOIN plan_groups vip USING(group_id) WHERE p.plan_id=m.plan_id AND vip.plan_id=1))
"""
WEB_EXPIRY = """SELECT max(o.expires) FROM lina_web.orders o WHERE o.account=a.id AND o.post IS NULL AND o.state='paid' AND o.expires>now()"""
EXPIRY = f"GREATEST(({WEB_EXPIRY}),({TG_EXPIRY}))"
ARCHIVE_EXPIRY = WEB_EXPIRY+" AND NOT o.telegram_access"


class Studio:
    def __init__(self, factory, bot, settings, username):
        self.factory, self.bot, self.settings, self.username = factory, bot, settings, username
        self.ready = False
        self.init_lock = asyncio.Lock()
        self.hash_slots = asyncio.Semaphore(2)
        self.image_slots = asyncio.Semaphore(1)
        self.web_slots = asyncio.Semaphore(max(2, min(12, (settings.db_pool_size + settings.db_max_overflow) // 3)))

    async def initialize(self):
        if self.ready:
            return
        async with self.init_lock:
            if not self.ready:
                async with self.factory.begin() as db:
                    from .creators import initialize_program
                    await run(db, "SELECT pg_advisory_xact_lock(647013210)")
                    for statement in Path(__file__).with_name("schema.sql").read_text(encoding="utf-8").split(";"):
                        if statement.strip():
                            await run(db, statement)
                    await initialize_program(db)
                self.ready = True

    async def limit(self, bucket, count, seconds):
        # Failures must count too, independently of the calling transaction.
        async with self.factory.begin() as db:
            value = await scalar(db, """
                INSERT INTO lina_web.throttle AS t(key,since,count) VALUES(:key,now(),1)
                ON CONFLICT(key) DO UPDATE SET
                count=CASE WHEN t.since<now()-make_interval(secs=>:sec) THEN 1 ELSE t.count+1 END,
                since=CASE WHEN t.since<now()-make_interval(secs=>:sec) THEN now() ELSE t.since END
                RETURNING count""", key=digest(bucket), sec=seconds)
            if secrets.randbelow(128) == 0:
                await run(db, "DELETE FROM lina_web.throttle WHERE since<now()-interval '2 days'")
                await run(db, "DELETE FROM lina_web.sessions WHERE expires<now()")
        require(value <= count, "Has hecho varios intentos. Espera un momento y vuelve a probar.", 429)


async def identity(db, studio, token):
    if not token or len(token) > 100:
        return None
    seed=staff_version()
    account = await row(db, f"""SELECT a.id,a.alias,a.email,a.phone,a.telegram_id,a.staff,s.staff_version,{EXPIRY} AS vip_until,
        CASE WHEN a.staff AND a.staff_seed_version=:seed THEN a.password END AS staff_hash,
        GREATEST(({ARCHIVE_EXPIRY}),({TG_EXPIRY})) IS NOT NULL AS archive
        FROM lina_web.accounts a JOIN lina_web.sessions s ON s.account=a.id
        WHERE s.token=:token AND s.expires>now() AND NOT a.blocked
        AND NOT EXISTS (SELECT 1 FROM users u WHERE u.telegram_id=a.telegram_id AND u.status IN ('BANNED','SUSPENDED'))""", token=digest(token),seed=seed)
    if account:
        stamp=account.pop("staff_version")
        expected=staff_session_stamp(seed,account.pop("staff_hash"))
        if account["staff"] and (not stamp or not expected or not hmac.compare_digest(stamp,expected)):
            return None
        role = await get_role(db, account["telegram_id"], studio.settings) if account["telegram_id"] else None
        account["admin"] = account["staff"] or role in (Role.OWNER, Role.ADMIN, Role.SUPERVISOR)
        account["vip"] = bool(account["vip_until"])
    return account


def staff_version():
    user=os.environ.get("LINA_ADMIN_USER","")
    password=os.environ.get("LINA_ADMIN_PASSWORD","")
    return hmac.new(password.encode(),("staff-session-v1:"+user).encode(),"sha256").hexdigest() if user and password else None


def staff_session_stamp(seed,override):
    return digest(seed+":"+override) if seed and override else seed


async def pricing(db, studio):
    plan = await db.get(Plan, PLAN_ID)
    require(plan is not None and plan.currency == "MXN", "El plan mensual necesita configuración.", 503)
    rate = plan_price_to_stars(plan, studio.settings)
    override = await scalar(db, "SELECT value FROM lina_web.settings WHERE key='plan_description'")
    from .plans import payment_options
    payments=await payment_options(db)
    return {"name":"Un mes VIP","days":plan.duration_days,"mxn":plan.price,"usd":rate.usd_amount,
            "stars":rate.stars_amount,"description":override if override is not None else (plan.description or ""),
            "bank":bool(payments["bank"]),"paypal":bool(payments["paypal"]),"stars_enabled":studio.settings.telegram_stars_enabled}, payments


def store_mxn_per_usd(monthly):
    if monthly["mxn"]<=0 or monthly["usd"]<=0:
        return None
    return (Decimal(monthly["mxn"])/Decimal(monthly["usd"])).quantize(Decimal(".000001"),rounding=ROUND_HALF_UP)


def amount_for(mxn, studio, monthly, usd_price=None):
    mxn = Decimal(mxn).quantize(CENT, rounding=ROUND_HALF_UP)
    usd = usd_price if usd_price is not None else (mxn * Decimal(monthly["usd"]) / Decimal(monthly["mxn"])).quantize(CENT, rounding=ROUND_HALF_UP)
    stars = max(1,int((usd * studio.settings.effective_stars_per_usd).quantize(Decimal(1), rounding=ROUND_HALF_UP)))
    return mxn, usd, stars


async def note(db, uid, body):
    await run(db, "INSERT INTO lina_web.notes(account,body) VALUES(:uid,:body)", uid=uid, body=body)


def install(app, factory, bot, settings, username):
    from . import accounts, analytics, commerce, creators, editorial, invites, media, paypal, plans, prospects, telegram  # register route definitions
    studio = Studio(factory, bot, settings, username)
    def wrap(handler, level):
        async def handle(request):
            try:
                if request.method not in ("GET","HEAD") and level!="webhook":
                    require(request.headers.get("X-Lina-Action") == "1", "Solicitud no autorizada.", 403)
                await studio.initialize()
                async with studio.web_slots, factory.begin() as db:
                    actor = await identity(db, studio, request.cookies.get(COOKIE))
                    if level not in ("public","webhook"):
                        require(actor, "Inicia sesión para continuar.", 401)
                    if level == "admin":
                        require(actor["admin"], "Acceso reservado a administración.", 403)
                    if level == "vip":
                        require(actor["archive"] or actor["admin"], "Este acceso corresponde a las membresías anteriores del archivo.", 403)
                    result = await handler(request, db, studio, actor)
                    return result if isinstance(result,web.StreamResponse) else answer(result)
            except Problem as error:
                return answer({"error":error.message},error.status)
        return handle
    for method,path,level,handler in routes:
        app.router.add_route(method,path,wrap(handler,level))
    return studio
