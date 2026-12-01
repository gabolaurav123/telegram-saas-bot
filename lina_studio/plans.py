from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from .core import CENT, endpoint, payload, require, row, rows, run, scalar, string
from .paypal import can_charge


async def payment_options(db):
    bank=await scalar(db,"""SELECT pm.instructions FROM payment_methods pm JOIN plan_payment_methods link ON link.payment_method_id=pm.id
        WHERE link.plan_id=1 AND pm.is_active AND pm.provider='BANK_TRANSFER' ORDER BY pm.sort_order,pm.id LIMIT 1""")
    app=await row(db,"SELECT id,secret_cipher FROM lina_web.paypal_apps WHERE environment='live' AND enabled")
    return {"bank":bank,"paypal":app["id"] if can_charge(app) else None}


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
    return {"plans":await catalog_plans(db,studio,True)}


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
