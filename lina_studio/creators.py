"""Solicitudes de bots para creadoras y administración privada del programa."""
import hmac
import logging
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import UUID

from .accounts import EMAIL, password_hash, verify_staff_password
from .core import CENT, COOKIE, digest, endpoint, payload, require, row, rows, run, scalar, staff_version, string

STAGES = ("new", "contacted", "setup", "active", "closed")
INTERESTS = ("subscriptions", "messages", "content", "full")
APPLICATION = "id,alias,telegram,email,interest,note,stage,internal_note,bot,rate,next_action,follow_on,revision,created_at,updated_at"
STAGE_NAMES = dict(zip(STAGES, ("Nueva", "Contactada", "En preparación", "Activa", "Cerrada")))
COMMISSION = """id,amount_usd,sale_usd,applied_rate,earned_on AS date,note,state,
                CASE WHEN state='paid' THEN reviewed_at END AS paid_at"""
PAGE_SIZE = 25


def iso_day(value):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        require(False, "Elige una fecha válida.")
    require(parsed.isoformat() == value, "Elige una fecha válida.")
    return parsed


async def add_activity(db, aid, actor, body):
    await run(db, """INSERT INTO lina_web.creator_activity(application,actor,body)
        VALUES(:aid,:actor,:body)""", aid=aid, actor=actor["id"], body=body)


async def initialize_program(db):
    encoded = os.environ.get("LINA_WEB_INITIAL_PASSWORD_HASH", "")
    if not encoded:
        return
    if not re.fullmatch(r"[0-9a-f]{32}\$[0-9a-f]{64}", encoded):
        logging.getLogger(__name__).warning("Formato no válido en LINA_WEB_INITIAL_PASSWORD_HASH.")
        return
    await run(db, """UPDATE lina_web.creator_program SET password_hash=:encoded,accepting=true
        WHERE id=1 AND password_hash IS NULL""", encoded=encoded)


def form_text(data, key, maximum, minimum=0):
    value = string(data, key, maximum, minimum)
    require("\x00" not in value, "Revisa el texto del formulario.")
    return value


def username(value, bot=False):
    if not value:
        return ""
    name = value.removeprefix("@")
    require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", name), "Escribe un usuario válido de Telegram.")
    require(not bot or name.lower().endswith("bot"), "El usuario del bot debe terminar en «bot».")
    return "@" + name


def request_id(data):
    raw = string(data, "request_id", 36, 36)
    try:
        return UUID(raw)
    except ValueError:
        require(False, "Vuelve a abrir el formulario para enviarlo.")


def decimal_field(raw, minimum, maximum):
    require(isinstance(raw, (str, int, float)) and len(str(raw)) <= 25, "Revisa el valor numérico.")
    try:
        value = Decimal(str(raw))
        valid = value.is_finite() and minimum <= value <= maximum and value == value.quantize(CENT)
    except (ValueError, InvalidOperation):
        valid = False
    require(valid, "Escribe un valor dentro del rango permitido, con hasta dos decimales.")
    return value.quantize(CENT)


def query_number(request, key, fallback):
    value = request.query.get(key)
    if value is None:
        return fallback
    require(re.fullmatch(r"[0-9]{1,18}", value), "Página inválida.")
    return int(value)


def new_password(data):
    value = string(data, "password", 128, 10, strip=False)
    require(value.strip() and value == data.get("repeat"), "Las contraseñas nuevas deben coincidir.")
    return value


async def verify_program_key(studio, entered, stored):
    require(stored, "Inicializa primero el acceso Web.", 409)
    candidate = await password_hash(studio, entered, stored.split("$")[0])
    require(hmac.compare_digest(stored, candidate), "Revisa la contraseña de Web.", 403)


async def access_until(request, db):
    return await scalar(db, """SELECT creator_access_until FROM lina_web.sessions
        WHERE token=:token AND creator_access_until>now() AND expires>now()""",
        token=digest(request.cookies.get(COOKIE, "")))


async def require_web(request, db):
    require(await access_until(request, db), "Desbloquea Web con su contraseña para continuar.", 423)


@endpoint("GET", "creators/program")
async def program(request, db, studio, actor):
    return await row(db, "SELECT accepting,intro FROM lina_web.creator_program WHERE id=1")


@endpoint("POST", "creators/apply")
async def apply(request, db, studio, actor):
    data = await payload(request)
    alias = form_text(data, "alias", 100, 2)
    email = form_text(data, "email", 254).casefold()
    telegram = username(form_text(data, "telegram", 33))
    require(email or telegram, "Incluye tu correo o tu usuario de Telegram.")
    require(not email or EMAIL.fullmatch(email), "Revisa el correo electrónico.")
    interest = data.get("interest")
    require(interest in INTERESTS, "Selecciona el servicio de tu interés.")
    note = form_text(data, "note", 1500)
    require(data.get("consent") is True, "Confirma que podemos contactarte por esta solicitud.")
    key = request_id(data)
    require(await scalar(db, "SELECT accepting FROM lina_web.creator_program WHERE id=1 FOR SHARE"),
            "La recepción de solicitudes está pausada.", 409)
    await studio.limit("creator-applications:all", 240, 600)
    await studio.limit("creator-application:" + (email or telegram.casefold()), 6, 3600)
    await run(db, """INSERT INTO lina_web.creator_applications(request_id,alias,email,telegram,interest,note)
        VALUES(:key,:alias,:email,:telegram,:interest,:note) ON CONFLICT(request_id) DO NOTHING""",
        key=key, alias=alias, email=email, telegram=telegram, interest=interest, note=note)
    return {"ok": True}


@endpoint("GET", "admin/web", "admin")
async def gate(request, db, studio, actor):
    configured = await scalar(db, "SELECT password_hash IS NOT NULL FROM lina_web.creator_program WHERE id=1")
    expires = await access_until(request, db)
    return {"configured": configured, "unlocked": bool(expires), "expires_at": expires}


@endpoint("POST", "admin/web/bootstrap", "admin")
async def bootstrap(request, db, studio, actor):
    require(actor["staff"], "Se necesita la cuenta principal de administración.", 403)
    data = await payload(request)
    password = new_password(data)
    current = string(data, "current", 256, 1, strip=False)
    await studio.limit("creator-bootstrap", 8, 600)
    stored = await scalar(db, "SELECT password_hash FROM lina_web.creator_program WHERE id=1 FOR UPDATE")
    require(stored is None, "El acceso Web ya está configurado.", 409)
    valid, _ = await verify_staff_password(db, studio, current, staff_version())
    require(valid, "Revisa la contraseña de administración.", 403)
    encoded = await password_hash(studio, password)
    await run(db, "UPDATE lina_web.creator_program SET password_hash=:encoded,accepting=true WHERE id=1", encoded=encoded)
    return {"ok": True}


@endpoint("POST", "admin/web/unlock", "admin")
async def unlock(request, db, studio, actor):
    password = string(await payload(request), "password", 128, 1, strip=False)
    await studio.limit(f"creator-unlock:{actor['id']}", 12, 600)
    stored = await scalar(db, "SELECT password_hash FROM lina_web.creator_program WHERE id=1 FOR SHARE")
    await verify_program_key(studio, password, stored)
    expires = await scalar(db, """UPDATE lina_web.sessions SET creator_access_until=LEAST(expires,now()+interval '30 minutes')
        WHERE token=:token AND expires>now() RETURNING creator_access_until""", token=digest(request.cookies.get(COOKIE, "")))
    require(expires, "Vuelve a iniciar sesión.", 401)
    return {"ok": True, "unlocked": True, "expires_at": expires}


@endpoint("POST", "admin/web/lock", "admin")
async def lock(request, db, studio, actor):
    await run(db, "UPDATE lina_web.sessions SET creator_access_until=NULL WHERE token=:token",
              token=digest(request.cookies.get(COOKIE, "")))
    return {"ok": True}


@endpoint("POST", "admin/web/password", "admin")
async def rotate(request, db, studio, actor):
    await require_web(request, db)
    data = await payload(request)
    current = string(data, "current", 128, 1, strip=False)
    password = new_password(data)
    require(password != current, "Elige una contraseña distinta de la actual.")
    await studio.limit(f"creator-password:{actor['id']}", 8, 600)
    stored = await scalar(db, "SELECT password_hash FROM lina_web.creator_program WHERE id=1 FOR UPDATE")
    await verify_program_key(studio, current, stored)
    encoded = await password_hash(studio, password)
    await run(db, "UPDATE lina_web.creator_program SET password_hash=:encoded WHERE id=1", encoded=encoded)
    await run(db, "UPDATE lina_web.sessions SET creator_access_until=NULL WHERE creator_access_until IS NOT NULL")
    return {"ok": True}


@endpoint("GET", "admin/web/desk", "admin")
async def desk(request, db, studio, actor):
    await require_web(request, db)
    stage = request.query.get("stage", "all")
    require(stage == "all" or stage in STAGES, "Estado desconocido.")
    query = request.query.get("q", "").strip()
    require(len(query) <= 200 and "\x00" not in query, "Acorta la búsqueda.")
    offset = query_number(request, "offset", 0)
    day = iso_day(request.query.get("day", date.today().isoformat()))
    queue = request.query.get("queue", "all")
    filters = {"all":"true", "overdue":"stage<>'closed' AND follow_on<:day",
               "today":"stage<>'closed' AND follow_on=:day", "new":"stage='new' AND follow_on IS NULL",
               "later":"stage<>'closed' AND follow_on>:day"}
    require(queue in filters, "Filtro de seguimiento desconocido.")
    matching = "(:stage='all' OR stage=:stage) AND strpos(lower(concat_ws(' ',alias,email,telegram,bot)),lower(:query))>0"
    applications = await rows(db, f"""SELECT {APPLICATION} FROM lina_web.creator_applications
        WHERE {matching}
        AND ({filters[queue]}) ORDER BY CASE WHEN stage='closed' THEN 5 WHEN follow_on<:day THEN 0
            WHEN follow_on=:day THEN 1 WHEN stage='new' AND follow_on IS NULL THEN 2
            WHEN follow_on>:day THEN 3 ELSE 4 END,follow_on,
            CASE WHEN stage='new' THEN id END ASC,id DESC LIMIT :limit OFFSET :offset""",
        stage=stage, day=day, query=query, limit=PAGE_SIZE+1, offset=offset)
    counts = dict.fromkeys(STAGES, 0)
    for item in await rows(db, "SELECT stage,count(*) AS total FROM lina_web.creator_applications GROUP BY stage"):
        counts[item["stage"]] = item["total"]
    totals = await row(db, """SELECT COALESCE(sum(amount_usd) FILTER (WHERE state='pending'),0) AS pending_usd,
        COALESCE(sum(amount_usd) FILTER (WHERE state='paid'),0) AS paid_usd FROM lina_web.creator_commissions""")
    settings = await program(request, db, studio, actor)
    queue_counts = await row(db, "SELECT "+", ".join(
        f"count(*) FILTER (WHERE {condition}) AS {name}" for name,condition in filters.items() if name!="all"
    )+" FROM lina_web.creator_applications WHERE "+matching, day=day, stage=stage, query=query)
    return {"settings": settings, "counts": counts, "totals": totals, "queue_counts":queue_counts, "day":day,
            "applications": applications[:PAGE_SIZE],
            "next_offset": offset+PAGE_SIZE if len(applications)>PAGE_SIZE else None}


@endpoint("POST", "admin/web/settings", "admin")
async def settings(request, db, studio, actor):
    await require_web(request, db)
    data = await payload(request)
    accepting = data.get("accepting")
    require(type(accepting) is bool, "Elige si se reciben solicitudes.")
    await run(db, "UPDATE lina_web.creator_program SET accepting=:accepting,intro=:intro WHERE id=1",
              accepting=accepting, intro=form_text(data, "intro", 600))
    return {"ok": True}


@endpoint("GET", r"admin/web/applications/{aid:[0-9]+}", "admin")
async def detail(request, db, studio, actor):
    await require_web(request, db)
    aid = application_id(request, "aid")
    app = await row(db, f"SELECT {APPLICATION} FROM lina_web.creator_applications WHERE id=:aid", aid=aid)
    require(app, "Solicitud no disponible.", 404)
    page = await rows(db, f"""SELECT {COMMISSION} FROM lina_web.creator_commissions
        WHERE application=:aid AND id<:before ORDER BY id DESC LIMIT :limit""",
        aid=aid, before=query_number(request, "before", 2**63-1), limit=PAGE_SIZE+1)
    return {"application": app, "commissions": page[:PAGE_SIZE],
            "next_before": page[PAGE_SIZE-1]["id"] if len(page)>PAGE_SIZE else None}


def application_id(request, name):
    value = request.match_info[name]
    require(len(value)<=18, "Identificador no válido.", 404)
    return int(value)


@endpoint("GET", r"admin/web/applications/{aid:[0-9]+}/activity", "admin")
async def activity(request, db, studio, actor):
    await require_web(request, db)
    aid = application_id(request, "aid")
    require(await scalar(db, "SELECT id FROM lina_web.creator_applications WHERE id=:aid", aid=aid),
            "Solicitud no disponible.", 404)
    events = await rows(db, """SELECT h.id,h.created_at,h.body,a.alias AS author FROM lina_web.creator_activity h
        LEFT JOIN lina_web.accounts a ON a.id=h.actor WHERE h.application=:aid AND h.id<:before
        ORDER BY h.id DESC LIMIT :limit""", aid=aid, before=query_number(request,"before",2**63-1), limit=PAGE_SIZE+1)
    return {"events":events[:PAGE_SIZE], "next_before":events[PAGE_SIZE-1]["id"] if len(events)>PAGE_SIZE else None}


@endpoint("POST", r"admin/web/applications/{aid:[0-9]+}", "admin")
async def update(request, db, studio, actor):
    await require_web(request, db)
    data = await payload(request)
    stage = data.get("stage")
    require(stage in STAGES, "Elige una etapa válida.")
    revision = data.get("revision")
    require(type(revision) is int and 0 < revision < 2**31, "Actualiza la ficha antes de guardar.", 409)
    bot = username(form_text(data, "bot", 33), bot=True)
    rate = data.get("rate")
    if rate not in ("", None):
        rate = decimal_field(rate, 0, 100)
    else:
        rate = None
    aid = application_id(request, "aid")
    current = await row(db, f"SELECT {APPLICATION} FROM lina_web.creator_applications WHERE id=:aid FOR UPDATE", aid=aid)
    require(current and current["revision"]==revision, "La ficha cambió. Actualízala antes de guardar de nuevo.", 409)
    note = form_text(data, "internal_note", 4000)
    task = form_text(data, "next_action", 220) if "next_action" in data else current["next_action"]
    follow = current["follow_on"]
    if "follow_on" in data:
        follow = iso_day(data["follow_on"]) if data["follow_on"] not in (None, "") else None
    if stage=="closed":
        task, follow = "", None
    changes = []
    if current["stage"] != stage:
        changes.append(f"Etapa: {STAGE_NAMES[current['stage']]} → {STAGE_NAMES[stage]}.")
    if (current["next_action"],current["follow_on"]) != (task,follow):
        changes.append("Seguimiento: "+(task or ("Contactar" if follow else "sin acción pendiente"))+
                       (" · "+follow.isoformat() if follow else "")+".")
    if current["bot"] != bot:
        changes.append("Bot asignado: "+(bot or "ninguno")+".")
    if current["rate"] != rate:
        changes.append("Comisión acordada: "+(f"{rate}%" if rate is not None else "sin definir")+".")
    if current["internal_note"] != note:
        changes.append("Notas internas actualizadas.")
    if changes:
        await run(db, """UPDATE lina_web.creator_applications SET stage=:stage,internal_note=:note,
            bot=:bot,rate=:rate,next_action=:task,follow_on=:follow,updated_at=now(),revision=revision+1 WHERE id=:aid""",
            aid=aid, stage=stage, bot=bot, rate=rate, note=note, task=task, follow=follow)
        await add_activity(db, aid, actor, "\n".join(changes))
    return {"ok": True}


@endpoint("POST", r"admin/web/applications/{aid:[0-9]+}/remove", "admin")
async def remove(request, db, studio, actor):
    await require_web(request, db)
    data = await payload(request)
    aid = application_id(request, "aid")
    revision = await scalar(db, "SELECT revision FROM lina_web.creator_applications WHERE id=:aid FOR UPDATE", aid=aid)
    require(revision is not None, "Solicitud no disponible.", 404)
    requested = data.get("revision")
    require(type(requested) is int and requested == revision, "La ficha cambió. Actualízala antes de eliminarla.", 409)
    has_commissions = await scalar(db, "SELECT EXISTS(SELECT 1 FROM lina_web.creator_commissions WHERE application=:aid)", aid=aid)
    require(not has_commissions, "Esta solicitud tiene comisiones registradas. Puedes cerrarla para conservar su historial.", 409)
    await run(db, "DELETE FROM lina_web.creator_applications WHERE id=:aid", aid=aid)
    return {"ok": True}


@endpoint("POST", r"admin/web/applications/{aid:[0-9]+}/commissions", "admin")
async def add_commission(request, db, studio, actor):
    await require_web(request, db)
    data = await payload(request)
    earned = iso_day(string(data, "date", 10, 10))
    key = request_id(data)
    note = form_text(data, "note", 500)
    aid = application_id(request,"aid")
    agreement = await row(db, "SELECT rate FROM lina_web.creator_applications WHERE id=:aid FOR UPDATE", aid=aid)
    require(agreement, "Solicitud no disponible.", 404)
    limit = Decimal("9999999.99")
    sale, rate = None, None
    if "sale_usd" in data:
        require("amount_usd" not in data, "Elige un solo método de cálculo.")
        sale = decimal_field(data["sale_usd"], CENT, limit)
        rate = decimal_field(data.get("expected_rate"), CENT, Decimal(100))
        amount = (sale*rate/100).quantize(CENT, rounding=ROUND_HALF_UP)
        require(amount >= CENT, "El porcentaje de esta venta da una comisión menor de un centavo.")
    else:
        amount = decimal_field(data.get("amount_usd"), CENT, limit)
    existing = await row(db, """SELECT amount_usd,sale_usd,applied_rate,earned_on,note FROM lina_web.creator_commissions
        WHERE application=:aid AND request_id=:key""", aid=aid, key=key)
    if existing:
        require(existing==dict(amount_usd=amount, sale_usd=sale, applied_rate=rate, earned_on=earned, note=note),
                "Ya existe una comisión con esa referencia y datos distintos.", 409)
        return {"ok":True}
    require(rate is None or rate==agreement["rate"], "Cambió el porcentaje acordado. Actualiza la ficha antes de registrar la venta.", 409)
    await run(db, """INSERT INTO lina_web.creator_commissions(application,request_id,amount_usd,sale_usd,applied_rate,earned_on,note,created_by)
        VALUES(:aid,:key,:amount,:sale,:rate,:earned,:note,:actor)""", aid=aid, key=key, amount=amount,
        sale=sale, rate=rate, earned=earned, note=note, actor=actor["id"])
    await add_activity(db, aid, actor, f"Comisión registrada: {amount} USD."+
                       (f" Venta de {sale} USD al {rate}%." if sale is not None else " Importe manual."))
    return {"ok": True}


@endpoint("POST", r"admin/web/commissions/{cid:[0-9]+}", "admin")
async def settle(request, db, studio, actor):
    await require_web(request, db)
    data = await payload(request)
    state = data.get("state")
    require(state in ("paid", "void"), "Estado de comisión no válido.")
    cid = application_id(request,"cid")
    item = await row(db, "SELECT id,state,amount_usd,application FROM lina_web.creator_commissions WHERE id=:cid FOR UPDATE", cid=cid)
    require(item, "Comisión no disponible.", 404)
    require(item["state"] in ("pending", state), "Esta comisión ya se cerró.", 409)
    if item["state"] == "pending":
        await run(db, """UPDATE lina_web.creator_commissions SET state=:state,reviewed_by=:actor,reviewed_at=now()
            WHERE id=:cid""", state=state, actor=actor["id"], cid=cid)
        label = "pagada" if state=="paid" else "anulada"
        await add_activity(db, item["application"], actor, f"Comisión {label}: {item['amount_usd']} USD.")
    return {"ok": True}
