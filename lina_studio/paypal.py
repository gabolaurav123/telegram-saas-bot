import asyncio
import os
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from aiohttp import BasicAuth, ClientError, ClientSession, ClientTimeout
from cryptography.fernet import Fernet, InvalidToken

from .core import Problem, endpoint, note, payload, require, row, rows, run, scalar, string, website

ORIGINS={"live":"https://api-m.paypal.com","sandbox":"https://api-m.sandbox.paypal.com"}
WEBHOOK_EVENTS = {"CHECKOUT.ORDER.APPROVED", "PAYMENT.CAPTURE.COMPLETED", "PAYMENT.CAPTURE.PENDING",
                  "PAYMENT.CAPTURE.DENIED", "PAYMENT.CAPTURE.REFUNDED", "PAYMENT.CAPTURE.REVERSED"}


def vault():
    try:
        return Fernet(os.environ.get("LINA_PAYPAL_KEY",""))
    except (ValueError,TypeError):
        raise Problem(503,"Falta configurar el cifrado de PayPal en el servicio de la API.")


def reveal(app):
    try:
        return vault().decrypt(app["secret_cipher"].encode()).decode()
    except InvalidToken:
        raise Problem(503,"La credencial de PayPal necesita volver a guardarse en Ajustes.")


def environment_status():
    try:
        vault()
        encryption_ready=True
    except Problem:
        encryption_ready=False
    try:
        public_url=website()
    except Problem:
        public_url=None
    return {"encryption_ready":encryption_ready,"public_url":public_url}


def can_charge(app):
    if not app:
        return False
    try:
        website()
        reveal(app)
        return True
    except Problem:
        return False


class Gateway:
    def __init__(self,environment,client_id,secret):
        self.base=ORIGINS[environment]
        self.auth=BasicAuth(client_id,secret)
        self.token=None

    async def __aenter__(self):
        self.http=ClientSession(timeout=ClientTimeout(total=12))
        try:
            data=await self.call("POST","/v1/oauth2/token",auth=self.auth,form={"grant_type":"client_credentials"})
            self.token=data.get("access_token")
            require(self.token,"PayPal no devolvió una autorización válida.",502)
        except BaseException:
            await self.http.close()
            raise
        return self

    async def __aexit__(self,*args):
        await self.http.close()

    async def call(self,method,path,body=None,*,auth=None,form=None,key=None,allow=()):
        headers={"Accept":"application/json"}
        if self.token:
            headers["Authorization"]="Bearer "+self.token
        if key:
            headers.update({"PayPal-Request-Id":key,"Prefer":"return=representation"})
        try:
            async with self.http.request(method,self.base+path,auth=auth,headers=headers,data=form,json=body,allow_redirects=False) as response:
                if response.status==204:
                    return {}
                data=await response.json(content_type=None)
                if 200<=response.status<300 or response.status in allow:
                    return data
                if response.status in (401,403):
                    raise Problem(400 if auth else 502,"PayPal rechazó las credenciales o sus permisos. Revisa el entorno y la aplicación.")
                raise Problem(502,"PayPal no pudo completar la operación. Vuelve a consultar el pedido.")
        except (ClientError,asyncio.TimeoutError,ValueError):
            raise Problem(503,"PayPal no respondió. Puedes volver a intentar desde el mismo pedido.")


def client(studio,app):
    return getattr(studio,"paypal_gateway",Gateway)(app["environment"],app["client_id"],reveal(app))


@endpoint("GET","admin/settings/paypal","admin")
async def settings_view(request,db,studio,actor):
    status=environment_status()
    configs=await rows(db,"""SELECT DISTINCT ON(environment) id,environment,client_id,secret_cipher,webhook_id,enabled,verified_at
        FROM lina_web.paypal_apps ORDER BY environment,enabled DESC,verified_at DESC,id DESC""")
    apps={}
    for config in configs:
        try:
            reveal(config)
            usable=True
        except Problem:
            usable=False
        config.pop("secret_cipher")
        config["has_secret"]=usable
        config["webhook_url"]=f"{status['public_url']}/studio-api/paypal/events/{config['id']}" if status["public_url"] else None
        apps[config["environment"]]=config
    return {"environment":status,"apps":apps}


@endpoint("POST","admin/settings/paypal","admin")
async def settings_save(request,db,studio,actor):
    data=await payload(request)
    env=data.get("environment")
    require(isinstance(env,str) and env in ORIGINS,"Elige Sandbox o Producción.")
    # Serialize changes to the selected PayPal app while retaining old order credentials.
    await run(db,"SELECT pg_advisory_xact_lock(647013212)")
    if data.get("action")=="disable":
        await run(db,"UPDATE lina_web.paypal_apps SET enabled=false WHERE environment=:env AND enabled",env=env)
        return {"ok":True}
    website()
    cid=string(data,"client_id",200,4)
    require(re.fullmatch(r"[A-Za-z0-9_.-]+",cid),"Revisa el Client ID de PayPal.")
    old=await row(db,"SELECT * FROM lina_web.paypal_apps WHERE environment=:env AND client_id=:cid",env=env,cid=cid)
    supplied=string(data,"secret",350,0)
    require(supplied or old,"Introduce el Client Secret de esta aplicación.")
    webhook=string(data,"webhook_id",150,0) if "webhook_id" in data else (old["webhook_id"] if old else "")
    require(not webhook or re.fullmatch("[A-Za-z0-9-]+",webhook),"Revisa el identificador del webhook.")
    secret=supplied or reveal(old)
    encrypted=vault().encrypt(secret.encode()).decode() if supplied else old["secret_cipher"]
    async with getattr(studio,"paypal_gateway",Gateway)(env,cid,secret):
        pass
    enabled=env=="live" and data.get("enabled") is True
    await run(db,"UPDATE lina_web.paypal_apps SET enabled=false WHERE environment=:env AND enabled",env=env)
    await run(db,"""INSERT INTO lina_web.paypal_apps(environment,client_id,secret_cipher,webhook_id,enabled)
        VALUES(:env,:cid,:cipher,:hook,:enabled) ON CONFLICT(environment,client_id) DO UPDATE SET
        secret_cipher=excluded.secret_cipher,webhook_id=excluded.webhook_id,enabled=excluded.enabled,verified_at=now()""",
        env=env,cid=cid,cipher=encrypted,hook=webhook,enabled=enabled)
    return {"ok":True}


@endpoint("POST","admin/settings/paypal/webhook","admin")
async def connect_webhook(request,db,studio,actor):
    await studio.limit("paypal-webhook-setup",12,300)
    await run(db,"SELECT pg_advisory_xact_lock(647013212)")
    app=await row(db,"SELECT * FROM lina_web.paypal_apps WHERE environment='live' AND enabled FOR UPDATE")
    require(app,"Habilita primero la aplicación de PayPal de Producción.",409)
    url=f"{website()}/studio-api/paypal/events/{app['id']}"
    path="/v1/notifications/webhooks"
    def events(hook):
        return {item["name"] for item in hook.get("event_types",[]) if item.get("name")}
    def event_list(names):
        return [{"name":name} for name in sorted(names)]
    async with client(studio,app) as gateway:
        collection=await gateway.call("GET",path)
        hook=next((item for item in collection.get("webhooks",[]) if item.get("url")==url),None)
        if hook is None:
            hook=await gateway.call("POST",path,{"url":url,"event_types":event_list(WEBHOOK_EVENTS)})
        hook_id=hook.get("id","")
        require(re.fullmatch(r"[A-Za-z0-9-]{1,150}",hook_id),"PayPal no devolvió el ID de notificaciones.",502)
        detail_path=f"{path}/{hook_id}"
        saved=await gateway.call("GET",detail_path)
        require(saved.get("url")==url and saved.get("id")==hook_id,"Revisa la URL del webhook en PayPal.",409)
        current=events(saved)
        if "*" not in current and not WEBHOOK_EVENTS.issubset(current):
            await gateway.call("PATCH",detail_path,[{"op":"replace","path":"/event_types","value":event_list(current|WEBHOOK_EVENTS)}])
            saved=await gateway.call("GET",detail_path)
        confirmed=events(saved)
        require(saved.get("url")==url and ("*" in confirmed or WEBHOOK_EVENTS.issubset(confirmed)),
                "PayPal aún no confirma los eventos de esta tienda. Vuelve a comprobarlo.",502)
    await run(db,"UPDATE lina_web.paypal_apps SET webhook_id=:hook,verified_at=now() WHERE id=:id",hook=hook_id,id=app["id"])
    return {"ok":True,"url":url,"events":sorted(WEBHOOK_EVENTS)}


async def owned_order(db,request,actor):
    order=await row(db,"""SELECT * FROM lina_web.orders WHERE id=:oid AND account=:uid AND method='paypal' AND paypal_app IS NOT NULL FOR UPDATE""",
                    oid=int(request.match_info["oid"]),uid=actor["id"])
    require(order,"Pedido de PayPal inexistente.",404)
    return order


async def order_app(db,order):
    return await row(db,"SELECT * FROM lina_web.paypal_apps WHERE id=:app",app=order["paypal_app"])


def reference(order):
    return "LC-WEB-"+str(order["id"])


@endpoint("POST",r"orders/{oid:\d+}/paypal/start","user")
async def start(request,db,studio,actor):
    order=await owned_order(db,request,actor)
    require(order["state"]=="open","Este pedido ya no está abierto.",409)
    if order["telegram_access"]:
        from .invites import assign
        require(await assign(db,order["id"],paid=False),"Se agotaron las invitaciones al canal de Telegram.",409)
    if order["paypal_order"] and order["invoice_url"]:
        return {"url":order["invoice_url"]}
    app=await order_app(db,order)
    require(app["enabled"] and app["environment"]=="live","PayPal está desactivado.",409)
    ref=reference(order)
    back=f"{website()}/pedido/{order['id']}"
    body={"intent":"CAPTURE","purchase_units":[{"reference_id":ref,"custom_id":ref,"invoice_id":ref,
          "description":order["title"][:120],"amount":{"currency_code":"USD","value":f"{order['usd']:.2f}"}}],
          "payment_source":{"paypal":{"experience_context":{"brand_name":"Lina Calof","shipping_preference":"NO_SHIPPING",
          "user_action":"PAY_NOW","return_url":back+"?paypal=volver","cancel_url":back+"?paypal=cancelado"}}}}
    async with client(studio,app) as gateway:
        remote=await gateway.call("POST","/v2/checkout/orders",body,key="LC-create-"+str(order["id"]))
    remote_id=remote.get("id","")
    url=next((link.get("href","") for link in remote.get("links",[]) if link.get("rel") in ("approve","payer-action")),"")
    dest=urlsplit(url)
    require(re.fullmatch("[A-Za-z0-9-]{6,64}",remote_id) and dest.scheme=="https" and dest.hostname in ("www.paypal.com","paypal.com") and not dest.username,
            "PayPal no devolvió el enlace de aprobación.",502)
    await run(db,"UPDATE lina_web.orders SET paypal_order=:remote,invoice_url=:url WHERE id=:oid",remote=remote_id,url=url,oid=order["id"])
    return {"url":url}


def matches(amount,order):
    try:
        return amount["currency_code"]=="USD" and Decimal(amount["value"])==order["usd"]
    except (KeyError,TypeError,InvalidOperation):
        return False


async def reconcile(db,studio,order,app):
    from .commerce import recompute_expiry, settle
    if order["state"] in ("cancelled","rejected","refunded"):
        return order["state"]
    remote_id=order["paypal_order"]
    require(remote_id,"Abre primero el pedido en PayPal.",409)
    path="/v2/checkout/orders/"+remote_id
    def get_unit(data):
        units=data.get("purchase_units") or []
        require(data.get("id")==remote_id and len(units)==1 and units[0].get("reference_id")==reference(order)
                and matches(units[0].get("amount"),order),"PayPal no confirmó el importe y la referencia de este pedido.",409)
        return units[0]
    async with client(studio,app) as gateway:
        data=await gateway.call("GET",path)
        unit=get_unit(data)
        if data.get("status")=="APPROVED" and order["state"]!="paid":
            if order["telegram_access"]:
                from .invites import assign
                await run(db,"SELECT id FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=order["account"])
                require(await assign(db,order["id"],paid=False),"Las invitaciones se agotaron antes del cobro. Vuelve a consultar tu pedido cuando haya disponibilidad.",409)
            # If the capture was already accepted but the response was lost, read the same order again.
            await gateway.call("POST",path+"/capture",{},key="LC-capture-"+str(order["id"]),allow=(422,))
            data=await gateway.call("GET",path)
            unit=get_unit(data)
    captures=unit.get("payments",{}).get("captures",[])
    if captures:
        require(len(captures)==1 and matches(captures[0].get("amount"),order),"El cobro de PayPal requiere revisión.",409)
        capture=captures[0]
        charge="paypal:"+str(capture.get("id") or "")
        require(charge!="paypal:" and (not order["charge"] or order["charge"]==charge),"No coincide el cobro de PayPal.",409)
        status=capture.get("status")
        if status=="COMPLETED" and data.get("status")=="COMPLETED":
            if order["state"]!="paid":
                await settle(db,order,charge=charge)
            return "paid"
        if status in ("REFUNDED","REVERSED") and order["state"]=="paid":
            await run(db,"SELECT id FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=order["account"])
            await run(db,"UPDATE lina_web.orders SET state='refunded',expires=NULL WHERE id=:oid",oid=order["id"])
            if not order["post"]:
                await recompute_expiry(db,order["account"])
            await note(db,order["account"],"PayPal confirmó la reversión de "+order["title"]+".")
            return "refunded"
        if order["state"]!="paid" and status=="PENDING":
            await run(db,"UPDATE lina_web.orders SET state='charging' WHERE id=:oid",oid=order["id"])
            return "charging"
        if order["state"]!="paid" and status in ("DECLINED","DENIED","FAILED","REFUNDED","REVERSED"):
            await run(db,"UPDATE lina_web.orders SET state='rejected' WHERE id=:oid",oid=order["id"])
            return "rejected"
    if data.get("status")=="VOIDED" and order["state"]!="paid":
        await run(db,"UPDATE lina_web.orders SET state='cancelled' WHERE id=:oid",oid=order["id"])
        return "cancelled"
    return order["state"]


@endpoint("POST",r"orders/{oid:\d+}/paypal/confirm","user")
async def confirm(request,db,studio,actor):
    order=await owned_order(db,request,actor)
    if order["state"]=="paid":
        return {"state":"paid"}
    await studio.limit(f"paypal-confirm:{order['id']}",15,300)
    return {"state":await reconcile(db,studio,order,await order_app(db,order))}


async def safe_to_cancel(db,studio,order):
    if order["paypal_order"]:
        app=await order_app(db,order)
        async with client(studio,app) as gateway:
            data=await gateway.call("GET","/v2/checkout/orders/"+order["paypal_order"])
        require(data.get("id")==order["paypal_order"] and data.get("status") in ("CREATED","SAVED","PAYER_ACTION_REQUIRED","VOIDED"),
                "PayPal ya está procesando este pago. Utiliza «Verificar pago».",409)


@endpoint("POST",r"paypal/events/{aid:\d+}","webhook")
async def webhook(request,db,studio,actor):
    aid=int(request.match_info["aid"])
    app=await row(db,"SELECT * FROM lina_web.paypal_apps WHERE id=:id AND environment='live' AND webhook_id<>''",id=aid)
    require(app,"Webhook no configurado.",404)
    fields={k:request.headers.get("PayPal-"+k.replace("_","-"),"") for k in ("auth_algo","cert_url","transmission_id","transmission_sig","transmission_time")}
    require(all(fields.values()) and all(len(v)<=2500 for v in fields.values()),"Firma incompleta.",403)
    event=await payload(request,128*1024)
    async with client(studio,app) as gateway:
        checked=await gateway.call("POST","/v1/notifications/verify-webhook-signature",{**fields,"webhook_id":app["webhook_id"],"webhook_event":event})
    require(checked.get("verification_status")=="SUCCESS","Firma de PayPal no válida.",403)
    resource=event.get("resource") or {}
    kind=event.get("event_type","")
    if kind=="CHECKOUT.ORDER.APPROVED":
        remote=resource.get("id")
    elif kind.startswith("PAYMENT.CAPTURE."):
        related=resource.get("supplementary_data",{}).get("related_ids",{})
        remote=related.get("order_id")
        if not remote:
            capture=related.get("capture_id") or resource.get("id","")
            for link in resource.get("links",[]):
                if link.get("rel")=="up" and "/v2/payments/captures/" in link.get("href",""):
                    capture=urlsplit(link["href"]).path.rsplit("/",1)[-1]
            remote=await scalar(db,"SELECT paypal_order FROM lina_web.orders WHERE paypal_app=:app AND charge=:charge",app=aid,charge="paypal:"+capture)
    else:
        return {"ok":True}
    if remote:
        order=await row(db,"SELECT * FROM lina_web.orders WHERE paypal_app=:app AND paypal_order=:id FOR UPDATE",app=aid,id=remote)
        if order:
            await reconcile(db,studio,order,app)
    return {"ok":True}
