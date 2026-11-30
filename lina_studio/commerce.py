import html
import re
import secrets
from datetime import timedelta

from aiogram.types import LabeledPrice

from .core import TG_EXPIRY, amount_for, endpoint, note, payload, pricing, require, row, rows, run, scalar
from .editorial import get_post


async def recompute_expiry(db,uid):
    end=None
    payments=await rows(db,"""SELECT id,paid_at,days,base_at FROM lina_web.orders WHERE account=:uid AND post IS NULL
        AND state='paid' ORDER BY paid_at,id""",uid=uid)
    for item in payments:
        start=max(t for t in (end,item["paid_at"],item["base_at"]) if t is not None)
        end=start+timedelta(days=item["days"])
        await run(db,"UPDATE lina_web.orders SET expires=:end WHERE id=:oid",end=end,oid=item["id"])


async def settle(db,order,charge=None,payer=None,reviewer=None):
    if order["state"]=="paid":
        return
    uid=order["account"]
    await run(db,"SELECT id FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=uid)
    base=await scalar(db,f"SELECT ({TG_EXPIRY}) FROM lina_web.accounts a WHERE a.id=:uid",uid=uid) if not order["post"] else None
    await run(db,"""UPDATE lina_web.orders SET state='paid',charge=:charge,payer=:payer,paid_at=now(),
        reviewer=:reviewer,reviewed_at=now(),base_at=:base WHERE id=:oid""",charge=charge,payer=payer,reviewer=reviewer,base=base,oid=order["id"])
    if not order["post"]:
        await recompute_expiry(db,uid)
    await note(db,uid,"Pago confirmado. Ya tienes acceso a "+order["title"]+".")


def order_output(order,bank):
    result={key:order[key] for key in ("id","title","method","state","mxn","usd","stars","invoice_url","post","created_at")}
    if bank and order["method"]=="bank" and order["state"]=="open":
        result["instructions"]=html.unescape(re.sub(r"<[^>]{1,100}>","",bank))
    return result


@endpoint("POST","orders","user")
async def checkout(request,db,studio,actor):
    data=await payload(request)
    uid=actor["id"]
    await studio.limit(f"orders:{uid}",24,600)
    plan,bank=await pricing(db,studio)
    method=data.get("method")
    require(method in ("bank","stars"),"Elige un método de pago.")
    require(method!="bank" or bank,"La transferencia está desactivada.")
    require(method!="stars" or plan["stars_enabled"],"Los pagos con Estrellas están desactivados.")
    require(method!="stars" or actor["telegram_id"],"Vincula Telegram en Mi cuenta para pagar con Estrellas.",409)
    pid=int(data.get("post") or 0) or None
    if pid:
        post=await get_post(db,pid,actor)
        require(post["published"] and post["access"]=="paid" and not post["owned"],"Este contenido ya está en tu biblioteca o no está a la venta.",409)
        title,days=post["title"],0
        mxn,usd,stars=amount_for(post["mxn"],studio,plan)
    else:
        title,days,mxn,usd,stars=plan["name"],plan["days"],plan["mxn"],plan["usd"],plan["stars"]
    await run(db,"SELECT id FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=uid)
    existing=await row(db,"""SELECT * FROM lina_web.orders WHERE account=:uid AND COALESCE(post,0)=:pid
        AND state IN ('open','review','charging') ORDER BY id LIMIT 1 FOR UPDATE""",uid=uid,pid=pid or 0)
    if existing:
        require(existing["method"]==method,"Tienes una compra abierta con otro método. Puedes verla o cancelarla en Mi cuenta.",409)
        return order_output(existing,bank)
    if pid:
        require(not await scalar(db,"SELECT id FROM lina_web.orders WHERE account=:uid AND post=:pid AND state='paid'",uid=uid,pid=pid),
                "Este contenido ya está en tu biblioteca.",409)
    invoice="linaw:"+secrets.token_urlsafe(24) if method=="stars" else None
    order=await row(db,"""INSERT INTO lina_web.orders(account,post,title,days,mxn,usd,stars,method,invoice)
        VALUES(:uid,:pid,:title,:days,:mxn,:usd,:stars,:method,:invoice) RETURNING *""",uid=uid,pid=pid,title=title,days=days,
        mxn=mxn,usd=usd,stars=stars,method=method,invoice=invoice)
    if method=="stars":
        order["invoice_url"]=await studio.bot.create_invoice_link(title=title[:32],description=("Lina Caloff · "+title)[:255],
            payload=invoice,currency="XTR",prices=[LabeledPrice(label=title[:32],amount=stars)],provider_token="")
        await run(db,"UPDATE lina_web.orders SET invoice_url=:url WHERE id=:oid",url=order["invoice_url"],oid=order["id"])
    return order_output(order,bank)


@endpoint("GET",r"orders/{oid:\d+}","user")
async def order_detail(request,db,studio,actor):
    order=await row(db,"SELECT * FROM lina_web.orders WHERE id=:oid AND account=:uid",oid=int(request.match_info["oid"]),uid=actor["id"])
    require(order,"Compra inexistente.",404)
    _,bank=await pricing(db,studio)
    return order_output(order,bank)


@endpoint("POST",r"orders/{oid:\d+}/cancel","user")
async def cancel(request,db,studio,actor):
    oid=await scalar(db,"UPDATE lina_web.orders SET state='cancelled' WHERE id=:oid AND account=:uid AND state='open' RETURNING id",
                     oid=int(request.match_info["oid"]),uid=actor["id"])
    require(oid,"La compra ya está en revisión o fue cerrada.",409)
    return {"ok":True}


@endpoint("POST",r"admin/orders/{oid:\d+}","admin")
async def review(request,db,studio,actor):
    data=await payload(request)
    order=await row(db,"SELECT * FROM lina_web.orders WHERE id=:oid FOR UPDATE",oid=int(request.match_info["oid"]))
    require(order and order["method"]=="bank" and order["state"]=="review" and order["proof"],"El pago ya fue revisado o falta el comprobante.",409)
    if data.get("action")=="approve":
        await settle(db,order,reviewer=actor["id"])
    else:
        require(data.get("action")=="reject","Acción inválida.")
        await run(db,"UPDATE lina_web.orders SET state='rejected',reviewer=:admin,reviewed_at=now() WHERE id=:oid",admin=actor["id"],oid=order["id"])
        await note(db,order["account"],"Tu comprobante de "+order["title"]+" fue rechazado. Puedes iniciar una compra nueva.")
    return {"ok":True}
