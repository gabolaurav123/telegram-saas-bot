import secrets

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, Message, PreCheckoutQuery
from aiogram.dispatcher.event.bases import SkipHandler

from app.models.enums import Role
from app.services.admins import get_role

from .commerce import recompute_expiry, settle
from .core import Problem, amount_for, digest, endpoint, note, pricing, require, row, run, scalar, website

router=Router(name="lina_studio")


def stars_invoice(title,payload,stars):
    return {"title":title[:32],"description":("Lina Calof · "+title)[:255],"payload":payload,
            "currency":"XTR","prices":[LabeledPrice(label=title[:32],amount=stars)],"provider_token":""}


@endpoint("POST","admin/settings/stars/test","admin")
async def test_stars_connection(request,db,studio,actor):
    require(studio.settings.telegram_stars_enabled,"Telegram Stars está desactivado en el bot.",409)
    await studio.limit("stars-test",8,300)
    plan,_=await pricing(db,studio)
    item=await row(db,"""SELECT title,mxn,usd_price FROM lina_web.posts
        WHERE section='contenido' AND access='paid' AND published AND NOT removed AND target IS NULL
        ORDER BY id DESC LIMIT 1""")
    stars=amount_for(item["mxn"],studio,plan,item["usd_price"])[2] if item else 1
    # A diagnostic payload cannot match an order. Its link stays on the server.
    invoice=stars_invoice("Prueba de la tienda","linaw:test:"+secrets.token_urlsafe(16),stars)
    try:
        bot=await studio.bot.get_me(request_timeout=10)
        require(bot.username and bot.username.casefold()==studio.username.casefold(),"La web y el bot usan cuentas de Telegram distintas.",409)
        link=await studio.bot.create_invoice_link(**invoice,request_timeout=12)
    except TelegramAPIError:
        raise Problem(502,"Telegram no pudo emitir la factura de prueba. Revisa la conexión del bot.")
    require(isinstance(link,str) and link.startswith("https://t.me/"),"Telegram no devolvió una factura válida.",502)
    return {"bot":bot.username,"stars":stars,"currency":"XTR"}


@router.message(Command("webcode"), F.chat.type=="private")
@router.message(CommandStart(deep_link=True,magic=F.args=="webcode"), F.chat.type=="private")
async def website_code(message: Message, session, studio):
    await studio.initialize()
    tg=message.from_user.id
    await studio.limit(f"tgcode:{tg}",12,600)
    code=secrets.token_hex(8).upper()
    await run(session,"""INSERT INTO lina_web.codes(telegram_id,token,expires) VALUES(:tg,:token,now()+interval '5 minutes')
        ON CONFLICT(telegram_id) DO UPDATE SET token=excluded.token,expires=excluded.expires""",tg=tg,token=digest(code))
    await session.commit()
    await message.answer("Tu código para la web de Lina Calof es <code>"+code+"</code>.\n"
                         "Caduca en 5 minutos. Escríbelo únicamente en Mi cuenta de la web y mantenlo en privado.",protect_content=True)


@router.pre_checkout_query(F.invoice_payload.startswith("linaw:"))
async def precheckout(query: PreCheckoutQuery, session, studio):
    await studio.initialize()
    item=await row(session,"""SELECT o.id,o.stars,o.state,o.telegram_access,o.checkout_ref,o.reviewed_at<now()-interval '15 minutes' AS stale,
        COALESCE(o.payer,a.telegram_id) AS expected_payer,a.blocked,p.published,
        EXISTS(SELECT 1 FROM users u WHERE u.telegram_id=:tg AND u.status IN ('BANNED','SUSPENDED')) AS tg_blocked
        FROM lina_web.orders o JOIN lina_web.accounts a ON a.id=o.account LEFT JOIN lina_web.posts p ON p.id=o.post
        WHERE o.invoice=:payload AND o.method='stars' FOR UPDATE OF o""",payload=query.invoice_payload,tg=query.from_user.id)
    ok=bool(item and (item["state"]=="open" or item["state"]=="charging" and (item["checkout_ref"]==query.id or item["stale"]))
            and not item["blocked"] and not item["tg_blocked"] and
            item["published"] is not False and item["expected_payer"]==query.from_user.id and
            query.currency=="XTR" and query.total_amount==item["stars"])
    if ok and item["telegram_access"]:
        from .invites import assign
        if not await assign(session,item["id"],paid=False):
            await query.answer(ok=False,error_message="Se agotaron las invitaciones al canal. Revisa tu pedido en la web.")
            return
    if ok:
        await run(session,"UPDATE lina_web.orders SET state='charging',reviewed_at=now(),checkout_ref=:ref WHERE id=:oid",oid=item["id"],ref=query.id)
        await session.commit()
    await query.answer(ok=ok,error_message=None if ok else "Abre el pedido desde la web de Lina Calof con la cuenta de Telegram que inició el pago.")


async def send_receipt(message,order):
    text="Pago confirmado. Entra con la misma cuenta que usaste en la tienda para abrir tu compra."
    try:
        url=f"{website()}/pedido/{order['id']}?entrega=1"
    except Problem:
        await message.answer("Pago confirmado. Abre Mi cuenta → Pedidos y pagos en la web de Lina Calof.")
        return
    label="Ver mi acceso a Telegram" if order["telegram_access"] else "Abrir mi compra"
    keyboard=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label,url=url)]])
    await message.answer(text,reply_markup=keyboard)


@router.message(F.successful_payment.invoice_payload.startswith("linaw:"))
async def success(message: Message, session, studio):
    await studio.initialize()
    p=message.successful_payment
    order=await row(session,"""SELECT o.*,a.telegram_id FROM lina_web.orders o JOIN lina_web.accounts a ON a.id=o.account
        WHERE o.invoice=:payload FOR UPDATE OF o""",payload=p.invoice_payload)
    if (not order or p.currency!="XTR" or p.total_amount!=order["stars"]
            or message.from_user.id!=(order["payer"] or order["telegram_id"])):
        return
    if order["state"] in ("cancelled","rejected"):
        await studio.bot.refund_star_payment(user_id=message.from_user.id,telegram_payment_charge_id=p.telegram_payment_charge_id)
        return
    if order["state"] in ("paid","refunded") and order["charge"]!=p.telegram_payment_charge_id:
        await studio.bot.refund_star_payment(user_id=message.from_user.id,telegram_payment_charge_id=p.telegram_payment_charge_id)
        return
    if order["state"] not in ("open","charging"):
        return
    await settle(session,order,p.telegram_payment_charge_id,message.from_user.id)
    await session.commit()
    await send_receipt(message,order)


@router.message(CommandStart(deep_link=True,magic=F.args.startswith("webpay_")),F.chat.type=="private")
async def web_invoice(message: Message,command,session,studio):
    await studio.initialize()
    tg=message.from_user.id
    await studio.limit(f"web-invoice:{tg}",16,600)
    token=command.args.removeprefix("webpay_")
    item=await row(session,"""SELECT o.*,a.blocked,a.telegram_id,p.published,
        EXISTS(SELECT 1 FROM users u WHERE u.telegram_id=:tg AND u.status IN ('BANNED','SUSPENDED')) AS tg_blocked
        FROM lina_web.orders o JOIN lina_web.accounts a ON a.id=o.account LEFT JOIN lina_web.posts p ON p.id=o.post
        WHERE o.invoice=:invoice AND o.method='stars' FOR UPDATE OF o""",invoice="linaw:"+token,tg=tg)
    if item and item["state"]=="paid" and item["payer"]==tg and not item["blocked"] and not item["tg_blocked"]:
        await send_receipt(message,item)
        return
    if (not item or item["state"] not in ("open","charging") or item["blocked"] or item["tg_blocked"] or
            item["published"] is False or item["telegram_id"] not in (None,tg) or item["payer"] not in (None,tg)):
        await message.answer("Este pedido no está disponible para esta cuenta. Abre tu pedido desde la web de Lina Calof.")
        return
    await run(session,"UPDATE lina_web.orders SET payer=:tg WHERE id=:oid",tg=tg,oid=item["id"])
    await session.commit()
    await studio.bot.send_invoice(chat_id=tg,**stars_invoice(item["title"],item["invoice"],item["stars"]),
                                  start_parameter="webpay_"+token,protect_content=True)


@router.message(F.refunded_payment.invoice_payload.startswith("linaw:"))
async def refund(message: Message, session, studio):
    await studio.initialize()
    p=message.refunded_payment
    order=await row(session,"SELECT * FROM lina_web.orders WHERE charge=:charge AND invoice=:invoice FOR UPDATE",
                    charge=p.telegram_payment_charge_id,invoice=p.invoice_payload)
    if order and order["state"]=="paid" and p.currency=="XTR" and p.total_amount==order["stars"]:
        await run(session,"SELECT id FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=order["account"])
        await run(session,"UPDATE lina_web.orders SET state='refunded',expires=NULL WHERE id=:oid",oid=order["id"])
        if not order["post"]:
            await recompute_expiry(session,order["account"])
        await note(session,order["account"],"Telegram confirmó el reembolso de "+order["title"]+".")


@router.channel_post()
@router.edited_channel_post()
@router.message(F.chat.type.in_({"group","supergroup"}))
@router.edited_message(F.chat.type.in_({"group","supergroup"}))
async def mirror(message: Message, session, studio):
    # None of the bot's private support conversations are a source for the VIP feed.
    if not (message.photo or message.video or message.animation or message.text or message.document):
        raise SkipHandler()
    await studio.initialize()
    chat=message.chat.id
    channel=await scalar(session,"""SELECT c.id FROM channels c JOIN plan_channels p ON p.channel_id=c.id
        WHERE p.plan_id=1 AND c.telegram_chat_id=:chat AND c.is_active""",chat=chat)
    group=await scalar(session,"""SELECT g.id FROM groups g JOIN plan_groups p ON p.group_id=g.id
        WHERE p.plan_id=1 AND g.telegram_chat_id=:chat AND g.is_active""",chat=chat) if not channel else None
    if not channel and not group:
        raise SkipHandler()
    if message.chat.type!="channel":
        if message.sender_chat and message.sender_chat.id==chat:
            pass
        elif message.sender_chat and message.is_automatic_forward:
            # A VIP discussion group can receive the posts of its linked Telegram channel.
            info=await studio.bot.get_chat(chat)
            if info.linked_chat_id!=message.sender_chat.id:
                raise SkipHandler()
            if await scalar(session,"""SELECT c.id FROM channels c JOIN plan_channels p ON p.channel_id=c.id
                WHERE p.plan_id=1 AND c.telegram_chat_id=:origin AND c.is_active""",origin=message.sender_chat.id):
                raise SkipHandler()
        elif message.from_user and not message.from_user.is_bot:
            role=await get_role(session,message.from_user.id,studio.settings)
            if role not in (Role.OWNER,Role.ADMIN,Role.SUPERVISOR):
                member=await studio.bot.get_chat_member(chat,message.from_user.id)
                if member.status not in ("creator","administrator"):
                    raise SkipHandler()
        else:
            raise SkipHandler()
    if message.text and message.text.startswith("/"):
        raise SkipHandler()
    asset,mime=None,None
    if message.photo:
        asset,mime=message.photo[-1],"image/jpeg"
    elif message.video or message.animation:
        asset=message.video or message.animation
        mime=asset.mime_type or "video/mp4"
    elif message.document:
        asset,mime=message.document,message.document.mime_type or ""
        if mime not in ("image/jpeg","image/png","image/webp","video/mp4","video/webm","video/quicktime"):
            raise SkipHandler()
    body=(message.caption or message.text or "").strip()
    generic="Video del club" if mime and mime.startswith("video/") else "Fotografía del club" if asset else "Nota del club"
    title=body.splitlines()[0][:110] if body else generic
    await run(session,"""INSERT INTO lina_web.posts(section,access,title,body,tg_chat,tg_message,tg_file,tg_type,tg_size,created_at)
        VALUES('vip','vip',:title,:body,:chat,:mid,:file,:mime,:size,:created)
        ON CONFLICT(tg_chat,tg_message) DO UPDATE SET title=excluded.title,body=excluded.body,
        media=CASE WHEN lina_web.posts.tg_file IS DISTINCT FROM excluded.tg_file THEN NULL ELSE lina_web.posts.media END,
        tg_file=excluded.tg_file,tg_type=excluded.tg_type,tg_size=excluded.tg_size WHERE NOT lina_web.posts.removed""",title=title,body=body,chat=chat,mid=message.message_id,
        file=asset.file_id if asset else None,mime=mime,size=asset.file_size if asset else None,created=message.date)
    # Group updates should remain available to the existing management routers.
    if message.chat.type!="channel":
        raise SkipHandler()
