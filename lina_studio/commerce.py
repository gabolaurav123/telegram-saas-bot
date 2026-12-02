import html
import re
import secrets
from datetime import timedelta

from .core import TG_EXPIRY, amount_for, endpoint, note, payload, pricing, require, row, rows, run, scalar
from .editorial import get_post
from .plans import display_plan
from .invites import assign, delivery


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
    if order["telegram_access"]:
        ready=await assign(db,order["id"],paid=True)
        await note(db,uid,"Pago confirmado. Tu invitación al canal de Telegram está en Mis compras." if ready
                   else "Pago confirmado. Te avisaremos cuando esté lista tu invitación al canal de Telegram.")
        return
    await note(db,uid,"Pago confirmado. Ya tienes acceso a "+order["title"]+".")


def order_output(order,payments):
    result={key:order[key] for key in ("id","title","method","state","mxn","usd","stars","invoice_url","post","created_at","telegram_access","expires")}
    result["paypal_api"]=bool(order["paypal_app"])
    if (order["method"]=="bank" or order["method"]=="paypal" and not order["paypal_app"]) and order["state"]=="open":
        instructions=order["pay_instructions"] or (payments.get("bank") if order["method"]=="bank" else "") or ""
        result["instructions"]=html.unescape(re.sub(r"<[^>]{1,100}>","",instructions))
    return result


@endpoint("POST","orders","user")
async def checkout(request,db,studio,actor):
    data=await payload(request)
    uid=actor["id"]
    await studio.limit(f"orders:{uid}",24,600)
    plan,payments=await pricing(db,studio)
    method=data.get("method")
    require(method in ("bank","stars","paypal"),"Elige un método de pago.")
    require(method=="stars" or payments.get(method),"Este método de pago aún no está disponible.")
    require(method!="stars" or plan["stars_enabled"],"Los pagos con Estrellas están desactivados.")
    pid=data.get("post") or None
    plan_id=data.get("plan") or (None if pid else 1)
    require((pid is None or type(pid) is int and 0<pid<2**63) and (plan_id is None or type(plan_id) is int and 0<plan_id<2**63) and not (pid and plan_id),"Producto no válido.")
    if pid:
        post=await get_post(db,pid,actor)
        require(post["published"] and post["access"]=="paid" and not post["purchase_id"],"Este contenido ya está en tu biblioteca o no está a la venta.",409)
        title,days=post["title"],0
        mxn,usd,stars=amount_for(post["mxn"],studio,plan,post["usd_price"])
    else:
        selected=await row(db,"SELECT * FROM lina_web.plans WHERE id=:pid AND active AND NOT archived FOR SHARE",pid=plan_id)
        require(selected,"Este plan ya no está en venta.",404)
        plan=display_plan(selected,plan,studio)
        title,days,mxn,usd,stars=plan["name"],plan["days"],plan["mxn"],plan["usd"],plan["stars"]
    await run(db,"SELECT id FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=uid)
    existing=await row(db,"""SELECT * FROM lina_web.orders WHERE account=:uid AND COALESCE(post,0)=:pid
        AND COALESCE(plan_id,1)=:plan AND state IN ('open','review','charging') ORDER BY id LIMIT 1 FOR UPDATE""",uid=uid,pid=pid or 0,plan=plan_id or 1)
    if existing:
        require(existing["method"]==method,"Tienes una compra abierta con otro método. Puedes verla o cancelarla en Mi cuenta.",409)
        if existing["telegram_access"] and existing["state"]=="open":
            require(await assign(db,existing["id"],paid=False),"Se agotaron las invitaciones a Telegram.",409)
        return order_output(existing,payments)
    if pid:
        require(not await scalar(db,"SELECT id FROM lina_web.orders WHERE account=:uid AND post=:pid AND state='paid'",uid=uid,pid=pid),
                "Este contenido ya está en tu biblioteca.",409)
    invoice="linaw:"+secrets.token_urlsafe(24) if method=="stars" else None
    order=await row(db,"""INSERT INTO lina_web.orders(account,post,plan_id,title,days,mxn,usd,stars,method,invoice,pay_instructions,paypal_app,telegram_access)
        VALUES(:uid,:pid,:plan,:title,:days,:mxn,:usd,:stars,:method,:invoice,:instructions,:app,:telegram) RETURNING *""",
        uid=uid,pid=pid,plan=plan_id,title=title,days=days,mxn=mxn,usd=usd,stars=stars,method=method,invoice=invoice,
        instructions=payments["bank"] if method=="bank" else None,app=payments["paypal"] if method=="paypal" else None,telegram=plan_id is not None)
    if order["telegram_access"]:
        require(await assign(db,order["id"],paid=False),"Se agotaron las invitaciones a Telegram. Aún puedes comprar fotos y videos.",409)
    if method=="stars":
        order["invoice_url"]=f"https://t.me/{studio.username}?start=webpay_"+invoice.split(":",1)[1]
    if order["invoice_url"]:
        await run(db,"UPDATE lina_web.orders SET invoice_url=:url WHERE id=:oid",url=order["invoice_url"],oid=order["id"])
    return order_output(order,payments)


@endpoint("GET",r"orders/{oid:\d+}","user")
async def order_detail(request,db,studio,actor):
    order=await row(db,"SELECT * FROM lina_web.orders WHERE id=:oid AND account=:uid",oid=int(request.match_info["oid"]),uid=actor["id"])
    require(order,"Compra inexistente.",404)
    from .plans import payment_options
    result=order_output(order,await payment_options(db))
    result["telegram"]=await delivery(db,order)
    return result


@endpoint("POST",r"orders/{oid:\d+}/cancel","user")
async def cancel(request,db,studio,actor):
    from .paypal import safe_to_cancel
    order=await row(db,"SELECT * FROM lina_web.orders WHERE id=:id AND account=:uid AND state='open' FOR UPDATE",
                    id=int(request.match_info["oid"]),uid=actor["id"])
    require(order,"La compra ya está en revisión o fue cerrada.",409)
    if order["paypal_app"]:
        await safe_to_cancel(db,studio,order)
    oid=await scalar(db,"UPDATE lina_web.orders SET state='cancelled' WHERE id=:oid AND account=:uid AND state='open' RETURNING id",
                     oid=int(request.match_info["oid"]),uid=actor["id"])
    require(oid,"La compra ya está en revisión o fue cerrada.",409)
    return {"ok":True}


@endpoint("POST",r"admin/orders/{oid:\d+}","admin")
async def review(request,db,studio,actor):
    data=await payload(request)
    order=await row(db,"SELECT * FROM lina_web.orders WHERE id=:oid FOR UPDATE",oid=int(request.match_info["oid"]))
    require(order and order["method"] in ("bank","paypal") and order["state"]=="review" and order["proof"],"El pago ya fue revisado o falta el comprobante.",409)
    if data.get("action")=="approve":
        await settle(db,order,reviewer=actor["id"])
    else:
        require(data.get("action")=="reject","Acción inválida.")
        await run(db,"UPDATE lina_web.orders SET state='rejected',reviewer=:admin,reviewed_at=now() WHERE id=:oid",admin=actor["id"],oid=order["id"])
        await note(db,order["account"],"Tu comprobante de "+order["title"]+" fue rechazado. Puedes iniciar una compra nueva.")
    return {"ok":True}
