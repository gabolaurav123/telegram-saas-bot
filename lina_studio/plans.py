import html
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlencode

from .core import CENT, endpoint, payload, require, row, rows, run, scalar, string


def paypal_recipient(value):
    """Only accept PayPal merchant identifiers, never an arbitrary checkout URL."""
    value = html.unescape(str(value or "")).strip()
    profile = re.search(r"(?<![\w./@-])(?:https?://)?(?:www\.)?(?:paypal\.me/|paypal\.com/paypalme/)([a-z0-9_-]{2,64})(?=[/?#\s<>'\".,)]|$)", value, re.I)
    if profile:
        return "https://paypal.me/" + profile.group(1)
    mail = re.search(r"(?<![\w.+-])([a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,24})\b", value, re.I)
    return mail.group(1) if mail else None


async def payment_options(db):
    methods = await rows(db, """SELECT pm.provider,pm.instructions,pm.account_data,t.message_template,pm.id
        FROM plan_payment_methods link JOIN payment_methods pm ON pm.id=link.payment_method_id
        LEFT JOIN plan_payment_messages t ON t.plan_id=link.plan_id AND t.payment_method_id=pm.id
        WHERE link.plan_id=1 AND pm.is_active AND pm.provider IN ('BANK_TRANSFER','PAYPAL')
        ORDER BY pm.sort_order,pm.id""")
    bank = next((m["instructions"] for m in methods if m["provider"]=="BANK_TRANSFER" and m["instructions"]), None)
    receiver = None
    for method in (m for m in methods if m["provider"]=="PAYPAL"):
        account = method["account_data"] or {}
        fields = [account.get(k) for k in ("paypal_me","payment_url","paypal_email","email","recipient","url","link")] if isinstance(account,dict) else []
        for field in [*fields, method["message_template"], method["instructions"]]:
            receiver = paypal_recipient(field)
            if receiver:
                break
        if not receiver:
            alternatives = await rows(db,"SELECT message_template FROM plan_payment_messages WHERE payment_method_id=:mid",mid=method["id"])
            choices = {destination for item in alternatives if (destination:=paypal_recipient(item["message_template"]))}
            receiver = choices.pop() if len(choices)==1 else None
        if receiver:
            break
    configured = await scalar(db,"SELECT value FROM lina_web.settings WHERE key='paypal_recipient'")
    return {"bank":bank,"paypal":receiver or paypal_recipient(configured)}


def paypal_url(receiver,order):
    if receiver.startswith("https://paypal.me/"):
        return f"{receiver}/{order['usd']:.2f}USD"
    return "https://www.paypal.com/cgi-bin/webscr?" + urlencode({
        "cmd":"_xclick","business":receiver,"amount":f"{order['usd']:.2f}","currency_code":"USD",
        "item_name":order["title"],"invoice":f"LC-WEB-{order['id']}","no_shipping":1})


async def catalog_plans(db,studio,manage=False,base=None):
    from .core import pricing
    if base is None:
        base,_=await pricing(db,studio)
    products=await rows(db,"SELECT * FROM lina_web.plans "+("" if manage else "WHERE active AND NOT archived ")+"ORDER BY id")
    return [display_plan(item,base,studio) for item in products]


def display_plan(item,base,studio):
    product={**base,**item}
    for key in ("description","mxn","days"):
        if item[key] is None:
            product[key]=base[key]
    mxn=product["mxn"]
    product["usd"]=item["usd"] or (mxn*base["usd"]/base["mxn"]).quantize(CENT,rounding=ROUND_HALF_UP)
    product["stars"]=item["stars"] or (base["stars"] if item["id"]==1 and not item["usd"] and not item["mxn"] else
        max(1,int((product["usd"]*studio.settings.effective_stars_per_usd).quantize(Decimal(1),rounding=ROUND_HALF_UP))))
    return product


@endpoint("GET","admin/plans","admin")
async def list_admin(request,db,studio,actor):
    payments=await payment_options(db)
    return {"plans":await catalog_plans(db,studio,True),"paypal":payments["paypal"]}


@endpoint("POST","admin/paypal","admin")
async def set_paypal(request,db,studio,actor):
    value=string(await payload(request),"recipient",254,0)
    recipient=paypal_recipient(value)
    require(not value or recipient and (value.casefold()==recipient.casefold() or value.rstrip("/").casefold()==recipient.casefold()),"Escribe un correo de PayPal o el enlace https://paypal.me/ de tu cuenta.")
    await run(db,"INSERT INTO lina_web.settings(key,value) VALUES('paypal_recipient',:val) ON CONFLICT(key) DO UPDATE SET value=excluded.value",val=recipient or "")
    return {"ok":True}


def number(data,key,maximum,whole=False):
    try:
        value=Decimal(str(data.get(key)))
        valid=value.is_finite() and 0<value<=maximum and value==value.quantize(Decimal(1) if whole else CENT)
    except (InvalidOperation,ValueError):
        valid=False
    require(valid,"Revisa el importe o la duración del plan.")
    return int(value) if whole else value


@endpoint("POST","admin/plans","admin")
@endpoint("POST",r"admin/plans/{plan:\d+}","admin")
async def save_plan(request,db,studio,actor):
    data=await payload(request)
    pid=int(request.match_info.get("plan",0))
    original=await row(db,"SELECT * FROM lina_web.plans WHERE id=:pid FOR UPDATE",pid=pid) if pid else None
    require(not pid or original,"Plan inexistente.",404)
    if data.get("action") in ("archive","restore"):
        require(original,"Plan inexistente.",404)
        await run(db,"UPDATE lina_web.plans SET archived=:archived,active=false WHERE id=:pid",pid=pid,archived=data["action"]=="archive")
        return {"id":pid}
    perks=data.get("benefits")
    require(isinstance(perks,list) and len(perks)<=20 and all(isinstance(p,str) and 0<len(p.strip())<=200 for p in perks),"Escribe un beneficio por línea, hasta 20.")
    require(isinstance(data.get("active"),bool),"Elige la visibilidad.")
    fields=dict(name=string(data,"name",140),description=string(data,"description",2000,0),benefits=[p.strip() for p in perks],
                days=number(data,"days",3660,True),mxn=number(data,"mxn",100000),usd=number(data,"usd",100000),
                stars=number(data,"stars",10000000,True),active=data["active"])
    if original:
        require(not original["archived"],"Restaura el plan antes de editarlo.",409)
        # Keep the monthly rate in sync with Telegram until an editor actually changes it.
        if pid==1:
            from .core import pricing
            base,_=await pricing(db,studio)
            shown=display_plan(original,base,studio)
            for key in ("days","mxn","usd","stars"):
                if original[key] is None and fields[key]==shown[key]:
                    fields[key]=None
        await run(db,"""UPDATE lina_web.plans SET name=:name,description=:description,benefits=:benefits,
            days=:days,mxn=:mxn,usd=:usd,stars=:stars,active=:active WHERE id=:pid""",pid=pid,**fields)
    else:
        pid=await scalar(db,"""INSERT INTO lina_web.plans(name,description,benefits,days,mxn,usd,stars,active)
            VALUES(:name,:description,:benefits,:days,:mxn,:usd,:stars,:active) RETURNING id""",**fields)
    return {"id":pid}
