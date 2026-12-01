import re

from .core import endpoint, note, payload, require, row, rows, run, scalar

# The imported rows reference the bot's live records. Revocation, expiry and joins
# therefore take effect without copying bearer URLs into a second inventory.
SOURCE = """generated_invite_links g JOIN channels c ON c.id=g.channel_id"""
POOL = "lina_web.telegram_invites i JOIN generated_invite_links g ON g.id=i.link_id JOIN channels c ON c.id=g.channel_id"
VALID = """NOT g.is_used AND NOT g.join_confirmed AND g.revoked_at IS NULL AND g.expire_at>now()
    AND g.membership_id IS NULL AND g.payment_request_id IS NULL AND c.is_active
    AND c.telegram_chat_id=g.telegram_chat_id
    AND EXISTS(SELECT 1 FROM plan_channels pc WHERE pc.plan_id=1 AND pc.channel_id=c.id)"""
FREE = """i.retired_at IS NULL AND i.delivered_at IS NULL AND (i.order_id IS NULL OR EXISTS(
    SELECT 1 FROM lina_web.orders held WHERE held.id=i.order_id AND (held.state IN ('cancelled','rejected','refunded')
    OR (held.state='open' AND i.reserved_at<now()-interval '24 hours'))))"""
INVITE = re.compile(r"https://(?:t\.me|telegram\.me)/(?:\+|joinchat/)([A-Za-z0-9_-]{1,128})")
CHANNEL_SETTING = "telegram_invite_channel"


async def lock_pool(db):
    await run(db,"SELECT pg_advisory_xact_lock(647013213)")


async def available(db):
    return await scalar(db,f"SELECT EXISTS(SELECT 1 FROM {POOL} WHERE {FREE} AND {VALID})")


async def assign(db,order_id,*,paid):
    await lock_pool(db)
    current=await row(db,f"""SELECT i.link_id,i.delivered_at,g.join_confirmed,({VALID}) AS usable FROM {POOL}
        WHERE i.order_id=:oid AND i.retired_at IS NULL FOR UPDATE OF i,g""",oid=order_id)
    if current and current["delivered_at"] and current["join_confirmed"]:
        return True
    if current and not current["usable"]:
        await run(db,"UPDATE lina_web.telegram_invites SET retired_at=now() WHERE link_id=:lid",lid=current["link_id"])
        current=None
    link=current["link_id"] if current else await scalar(db,f"""SELECT i.link_id FROM {POOL}
        WHERE {FREE} AND {VALID} ORDER BY g.expire_at,i.link_id LIMIT 1 FOR UPDATE OF i,g""")
    if not link:
        return False
    await run(db,"""UPDATE lina_web.telegram_invites SET order_id=:oid,reserved_at=now(),
        delivered_at=CASE WHEN :paid THEN COALESCE(delivered_at,now()) ELSE delivered_at END WHERE link_id=:lid""",
        oid=order_id,paid=paid,lid=link)
    return True


async def delivery(db,order):
    if not order["telegram_access"] or order["state"]!="paid":
        return None
    active=await scalar(db,"SELECT expires>now() FROM lina_web.orders WHERE id=:oid AND state='paid'",oid=order["id"])
    if not active:
        return {"state":"expired"}
    link=await row(db,f"""SELECT g.invite_link,g.expire_at,g.join_confirmed,c.title,({VALID}) AS usable
        FROM {POOL} WHERE i.order_id=:oid AND i.delivered_at IS NOT NULL AND i.retired_at IS NULL""",oid=order["id"])
    if link and link["join_confirmed"]:
        return {"state":"joined","channel":link["title"]}
    if link and link["usable"]:
        return {"state":"ready","url":link["invite_link"],"valid_until":link["expire_at"],"channel":link["title"]}
    return {"state":"waiting"}


@endpoint("POST",r"orders/{oid:\d+}/telegram","user")
async def claim(request,db,studio,actor):
    order=await row(db,"""SELECT * FROM lina_web.orders WHERE id=:oid AND account=:uid FOR UPDATE""",
                    oid=int(request.match_info["oid"]),uid=actor["id"])
    require(order,"Compra inexistente.",404)
    require(order["telegram_access"] and order["state"]=="paid","La invitación se entrega al confirmar el pago.",409)
    status=await delivery(db,order)
    if status["state"]=="waiting":
        await assign(db,order["id"],paid=True)
        status=await delivery(db,order)
    return status


WAITING = f"""SELECT o.id,o.account FROM lina_web.orders o WHERE o.telegram_access AND o.state='paid' AND o.expires>now()
    AND NOT EXISTS(SELECT 1 FROM {POOL} WHERE i.order_id=o.id AND i.retired_at IS NULL
    AND i.delivered_at IS NOT NULL AND (g.join_confirmed OR ({VALID})))"""


@endpoint("GET","admin/telegram-invites","admin")
async def inventory(request,db,studio,actor):
    counts=await row(db,f"""SELECT count(*) FILTER(WHERE {FREE} AND {VALID}) AS available,
        count(*) FILTER(WHERE i.retired_at IS NULL AND i.delivered_at IS NULL AND NOT ({FREE}) AND {VALID}) AS reserved,
        count(*) FILTER(WHERE i.delivered_at IS NOT NULL) AS delivered,
        count(*) FILTER(WHERE i.delivered_at IS NULL AND (i.retired_at IS NOT NULL OR NOT ({VALID}))) AS inactive
        FROM {POOL}""")
    counts["waiting"]=await scalar(db,"SELECT count(*) FROM ("+WAITING+") pending")
    counts["channel"]=await scalar(db,"""SELECT c.title FROM channels c JOIN lina_web.settings s ON s.value=CAST(c.id AS text)
        WHERE s.key=:key""",key=CHANNEL_SETTING)
    return counts


@endpoint("POST","admin/telegram-invites","admin")
async def import_invites(request,db,studio,actor):
    text=(await payload(request,maximum=65536)).get("links")
    require(isinstance(text,str),"Pega las invitaciones del bot.")
    urls=[entry.rstrip(".)]") for entry in re.findall(r"""https?://[^\s<>"',;]+""",text)]
    require(0<len(urls)<=500,"Pega entre 1 y 500 enlaces del bot.")
    parsed=[INVITE.fullmatch(url) for url in urls]
    require(all(parsed),"Hay un enlace con formato incorrecto. Pega el mensaje de /addmember o una invitación por línea.")
    tokens={match[1] for match in parsed}
    variants=[f"https://{host}/{prefix}{token}" for token in tokens for host in ("t.me","telegram.me") for prefix in ("+","joinchat/")]
    await lock_pool(db)
    found=await rows(db,f"""SELECT g.id,g.channel_id,g.invite_link,({VALID}) AS usable,
        EXISTS(SELECT 1 FROM lina_web.telegram_invites i WHERE i.link_id=g.id) AS imported
        FROM {SOURCE} WHERE g.invite_link=ANY(CAST(:urls AS text[])) FOR UPDATE OF g""",urls=variants)
    require(len(found)==len(tokens) and all(r["usable"] or r["imported"] for r in found),
            "Alguna invitación no está disponible para la tienda. Genérala con /addmember para el canal VIP y revisa que siga vigente.")
    channel=found[0]["channel_id"]
    previous=await scalar(db,"SELECT value FROM lina_web.settings WHERE key=:key",key=CHANNEL_SETTING)
    require(all(r["channel_id"]==channel for r in found) and (not previous or previous==str(channel)),
            "El lote debe corresponder al mismo canal de Telegram que entrega la tienda.")
    await run(db,"INSERT INTO lina_web.settings(key,value) VALUES(:key,:channel) ON CONFLICT DO NOTHING",key=CHANNEL_SETTING,channel=str(channel))
    ids=[r["id"] for r in found if not r["imported"]]
    if ids:
        await run(db,"INSERT INTO lina_web.telegram_invites(link_id) SELECT unnest(CAST(:ids AS int[])) ON CONFLICT DO NOTHING",ids=ids)
    assigned=0
    for pending in await rows(db,WAITING+" ORDER BY o.paid_at,o.id LIMIT 500"):
        if not await assign(db,pending["id"],paid=True):
            break
        await note(db,pending["account"],"Tu invitación al canal de Telegram está disponible en Mis compras.")
        assigned+=1
    return {"added":len(ids),"duplicates":len(urls)-len(ids),"fulfilled":assigned}
