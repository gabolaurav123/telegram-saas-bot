import asyncio
import hashlib
import hmac
import os
import re
import secrets

from app.models.enums import Role
from app.services.admins import get_role

from .core import COOKIE, EXPIRY, answer, digest, endpoint, note, payload, pricing, store_mxn_per_usd, require, row, rows, run, scalar, staff_session_stamp, staff_version, string
from .analytics import edge_country
from .plans import catalog_plans

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
DUMMY = "00"*16 + "$" + "00"*32


async def password_hash(studio, password, salt=None):
    salt = salt or secrets.token_hex(16)
    async with studio.hash_slots:
        value = await asyncio.to_thread(hashlib.scrypt, password.encode(), salt=bytes.fromhex(salt),
                                        n=32768, r=8, p=1, maxmem=64*1024*1024, dklen=32)
    return salt + "$" + value.hex()


def contact_input(data):
    require(bool(data.get("email")) != bool(data.get("phone")), "Elige un correo electrónico o un número de teléfono.")
    if data.get("email"):
        value = string(data, "email", 254, 3).casefold()
        require(EMAIL.fullmatch(value), "Revisa el correo electrónico.")
        return "email", value
    value = re.sub(r"[\s().-]", "", string(data, "phone", 45))
    if value.startswith("00"):
        value = "+" + value[2:]
    elif re.fullmatch(r"[0-9]{10}", value):
        value = "+52" + value
    elif re.fullmatch(r"52[0-9]{10}", value):
        value = "+" + value
    require(re.fullmatch(r"\+[1-9][0-9]{7,14}", value), "Escribe tu teléfono con el código de país, por ejemplo +52 seguido de 10 dígitos.")
    return "phone", value


async def new_session(db, uid, data=None, staff_stamp=None):
    token = secrets.token_urlsafe(32)
    lifetime=8*3600 if staff_stamp else 30*86400
    await run(db, """INSERT INTO lina_web.sessions(token,account,expires,staff_version)
        VALUES(:token,:uid,now()+make_interval(secs=>:life),:stamp)""", token=digest(token),uid=uid,life=lifetime,stamp=staff_stamp)
    response = answer(data or {"ok":True})
    response.set_cookie(COOKIE,token,max_age=lifetime,secure=True,httponly=True,samesite="Lax",path="/")
    return response


@endpoint("GET","home")
async def home(request, db, studio, me):
    from .invites import available
    base,payments=await pricing(db,studio)
    plans=await catalog_plans(db,studio,base=base)
    cover=await row(db,"""SELECT p.id,p.title,p.art,p.media FROM lina_web.settings s JOIN lina_web.posts p ON s.value=CAST(p.id AS text)
        JOIN lina_web.media m ON m.id=p.media WHERE s.key='cover' AND p.published AND NOT p.removed AND p.access='public'
        AND p.target IS NULL AND m.mime LIKE 'image/%'""")
    if cover:
        cover["url"]=f"/studio-api/posts/{cover['id']}/media" if cover.pop("media") else None
    return {"store_mxn_per_usd":store_mxn_per_usd(base),"me":me,"plan":next((p for p in plans if p["id"]==1),None),"plans":plans,"bot":studio.username,"cover":cover,"telegram_available":await available(db),
            "payments":{"bank":bool(payments["bank"]),"paypal":bool(payments["paypal"]),"stars_enabled":studio.settings.telegram_stars_enabled}}


@endpoint("GET","health")
async def health(request, db, studio, me):
    sources=await scalar(db,"""SELECT (SELECT count(*) FROM channels c JOIN plan_channels pc ON pc.channel_id=c.id WHERE pc.plan_id=1 AND c.is_active)
        + (SELECT count(*) FROM groups g JOIN plan_groups pg ON pg.group_id=g.id WHERE pg.plan_id=1 AND g.is_active)""")
    return {"ok":True,"vip_sources":sources}


@endpoint("POST","register")
async def register(request, db, studio, me):
    data = await payload(request)
    contact, value = contact_input(data)
    await studio.limit("register:"+value, 5, 3600)
    await studio.limit("register:all", 120, 600)
    pw = string(data,"password",128,10,False)
    require(pw == data.get("repeat"), "Las contraseñas deben coincidir.")
    hashed = await password_hash(studio,pw)
    # Contact details are private and never used as the public byline.
    alias = "Lectura " + secrets.token_hex(3)
    uid = await scalar(db, f"""INSERT INTO lina_web.accounts({contact},password,alias,country) VALUES(:value,:pw,:alias,:country)
        ON CONFLICT DO NOTHING RETURNING id""", value=value, pw=hashed, alias=alias,country=edge_country(request))
    require(uid, "Ya existe una cuenta con ese dato. Puedes iniciar sesión o recuperar tu acceso.", 409)
    await note(db, uid, "Bienvenido al estudio. Puedes elegir tu nombre público en Mi cuenta.")
    return await new_session(db,uid)


@endpoint("POST","login")
async def login(request, db, studio, me):
    data = await payload(request)
    identifier = string(data,"identifier",254) if "identifier" in data else None
    if identifier:
        if "@" in identifier:
            contact, value = contact_input({"email":identifier})
        elif re.fullmatch(r"[0-9\s()+.\-]+",identifier):
            contact, value = contact_input({"phone":identifier})
        else:
            return await authenticate_staff(db,studio,identifier,string(data,"password",256,1,False))
    else:
        contact, value = contact_input(data)
    await studio.limit("login:"+value, 14, 600)
    await studio.limit("login:all", 360, 60)
    account = await row(db, f"SELECT id,password,blocked FROM lina_web.accounts WHERE {contact}=:value", value=value)
    if not account and identifier and hmac.compare_digest(digest(identifier),digest(os.environ.get("LINA_ADMIN_USER",""))):
        return await authenticate_staff(db,studio,identifier,string(data,"password",256,1,False))
    pw = string(data,"password",128,1,False)
    stored = account["password"] if account else DUMMY
    candidate = await password_hash(studio,pw,stored.split("$")[0])
    require(hmac.compare_digest(stored,candidate) and account and not account["blocked"], "Revisa tus datos de acceso.", 401)
    return await new_session(db,account["id"])


async def verify_staff_password(db,studio,password,seed):
    staff=await row(db,"SELECT id,password,staff_seed_version FROM lina_web.accounts WHERE staff FOR UPDATE")
    override=staff["password"] if staff and staff["staff_seed_version"]==seed and seed else None
    if override:
        candidate=await password_hash(studio,password,override.split("$")[0])
        valid=hmac.compare_digest(override,candidate)
    else:
        valid=hmac.compare_digest(digest(password),digest(os.environ.get("LINA_ADMIN_PASSWORD","")))
    return bool(seed and valid),staff_session_stamp(seed,override)


@endpoint("POST","admin/login")
async def staff_login(request,db,studio,me):
    data=await payload(request)
    return await authenticate_staff(db,studio,string(data,"username",140),string(data,"password",256,1,False))


async def authenticate_staff(db,studio,name,password):
    await studio.limit("staff-login:all",24,600)
    valid_name=hmac.compare_digest(digest(name),digest(os.environ.get("LINA_ADMIN_USER","")))
    valid_password,stamp=await verify_staff_password(db,studio,password,staff_version())
    require(valid_name and valid_password,"Revisa tus datos de acceso.",401)
    uid=await scalar(db,"""INSERT INTO lina_web.accounts(staff,password,alias) VALUES(true,'','Administración')
        ON CONFLICT(staff) WHERE staff DO UPDATE SET staff=true RETURNING id""")
    return await new_session(db,uid,staff_stamp=stamp)


@endpoint("POST","admin/settings/password","admin")
async def change_staff_password(request,db,studio,me):
    require(me["staff"],"Inicia sesión con el usuario de administración para cambiar su contraseña.",403)
    data=await payload(request)
    new=string(data,"password",128,10,False)
    require(new==data.get("repeat"),"Las contraseñas nuevas no coinciden.")
    current=string(data,"current",256,1,False)
    await studio.limit("staff-password",12,600)
    seed=staff_version()
    valid,_=await verify_staff_password(db,studio,current,seed)
    require(valid,"Revisa tu contraseña actual.",403)
    stored=await password_hash(studio,new)
    await run(db,"UPDATE lina_web.accounts SET password=:pw,staff_seed_version=:seed WHERE id=:uid AND staff",
              pw=stored,seed=seed,uid=me["id"])
    await run(db,"DELETE FROM lina_web.sessions WHERE account=:uid",uid=me["id"])
    return await new_session(db,me["id"],staff_stamp=staff_session_stamp(seed,stored))


@endpoint("POST","logout")
async def logout(request, db, studio, me):
    await run(db, "DELETE FROM lina_web.sessions WHERE token=:token", token=digest(request.cookies.get(COOKIE,"")))
    response = answer({"ok":True})
    response.del_cookie(COOKIE,path="/")
    return response


@endpoint("POST","account")
async def change_account(request, db, studio, me):
    require(me, "Inicia sesión para continuar.", 401)
    data = await payload(request)
    uid = me["id"]
    action = data.get("action")
    require(not me["staff"] or action=="alias","Puedes cambiar la contraseña del equipo en Administración → Ajustes.",403)
    if action == "alias":
        await run(db, "UPDATE lina_web.accounts SET alias=:alias WHERE id=:uid",alias=string(data,"alias",40,2),uid=uid)
    elif action == "link":
        await studio.limit(f"link:{uid}",10,600)
        code = string(data,"code",60).upper().replace("-","").replace(" ","")
        tg = await scalar(db,"DELETE FROM lina_web.codes WHERE token=:token AND expires>now() RETURNING telegram_id",token=digest(code))
        require(tg, "El código venció o es incorrecto.")
        await run(db,"SELECT pg_advisory_xact_lock(:tg)",tg=tg)
        require(not me["telegram_id"] or me["telegram_id"]==tg, "Esta cuenta ya tiene otro Telegram vinculado.",409)
        require(not await scalar(db,"SELECT id FROM lina_web.accounts WHERE telegram_id=:tg AND id<>:uid",tg=tg,uid=uid),
                "Este Telegram ya está vinculado a otra cuenta.",409)
        require(not await scalar(db,"SELECT id FROM users WHERE telegram_id=:tg AND status IN ('BANNED','SUSPENDED')",tg=tg),
                "Esta cuenta de Telegram está bloqueada.",403)
        await run(db,"UPDATE lina_web.accounts SET telegram_id=:tg WHERE id=:uid",tg=tg,uid=uid)
        await note(db,uid,"Tu cuenta de Telegram quedó vinculada.")
    elif action in ("password","recovery","close"):
        await studio.limit(f"password:{uid}",10,600)
        old = string(data,"current",128,1,False)
        stored = await scalar(db,"SELECT password FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=uid)
        require(hmac.compare_digest(stored,await password_hash(studio,old,stored.split("$")[0])), "Revisa tu contraseña actual.",403)
        if action == "close":
            contact="phone" if me["phone"] else "email"
            _, confirmed=contact_input({contact:data.get("confirm")})
            require(not me["admin"] and confirmed==me[contact],"Confirma el dato con el que registraste tu cuenta.",403)
            unresolved=await scalar(db,"SELECT id FROM lina_web.orders WHERE account=:uid AND state IN ('charging','review') LIMIT 1",uid=uid)
            require(not unresolved,"Tu cuenta tiene pagos en proceso. Espera a que se resuelvan.",409)
            from .paypal import safe_to_cancel
            for order in await rows(db,"SELECT * FROM lina_web.orders WHERE account=:uid AND state='open' AND paypal_order IS NOT NULL FOR UPDATE",uid=uid):
                await safe_to_cancel(db,studio,order)
            await run(db,"UPDATE lina_web.orders SET state='cancelled' WHERE account=:uid AND state='open'",uid=uid)
            await run(db,"DELETE FROM lina_web.sessions WHERE account=:uid",uid=uid)
            for table in ("hearts","comments","notes","chats"):
                await run(db,f"DELETE FROM lina_web.{table} WHERE account=:uid",uid=uid)
            await run(db,"DELETE FROM lina_web.orders WHERE account=:uid AND state='cancelled' AND charge IS NULL AND proof IS NULL AND checkout_ref IS NULL",uid=uid)
            has_history=await scalar(db,"""SELECT EXISTS(SELECT 1 FROM lina_web.orders WHERE account=:uid OR reviewer=:uid)
                OR EXISTS(SELECT 1 FROM lina_web.posts WHERE target=:uid) OR EXISTS(SELECT 1 FROM lina_web.media WHERE owner=:uid)
                OR EXISTS(SELECT 1 FROM lina_web.briefs WHERE account=:uid AND post IS NOT NULL)""",uid=uid)
            await run(db,"DELETE FROM lina_web.briefs WHERE account=:uid AND post IS NULL",uid=uid)
            if has_history:
                await run(db,"""UPDATE lina_web.accounts SET blocked=true,email=:redacted,phone=NULL,country=NULL,alias='Cuenta cerrada',password='',telegram_id=NULL,
                    recovery=NULL WHERE id=:uid""",uid=uid,redacted=secrets.token_hex(24)+"@closed.invalid")
            else:
                await run(db,"DELETE FROM lina_web.accounts WHERE id=:uid",uid=uid)
            result=answer({"ok":True})
            result.del_cookie(COOKIE,path="/")
            return result
        if action == "recovery":
            recovery = secrets.token_urlsafe(24)
            await run(db,"UPDATE lina_web.accounts SET recovery=:code WHERE id=:uid", code=digest(recovery),uid=uid)
            return {"recovery":recovery}
        new = string(data,"password",128,10,False)
        require(new == data.get("repeat"),"Las contraseñas deben coincidir.")
        await run(db,"UPDATE lina_web.accounts SET password=:pw WHERE id=:uid",pw=await password_hash(studio,new),uid=uid)
        await run(db,"DELETE FROM lina_web.sessions WHERE account=:uid",uid=uid)
        await note(db,uid,"Se actualizó tu contraseña y se cerraron tus otras sesiones.")
        return await new_session(db,uid)
    else:
        require(False, "Acción inválida.")
    return {"ok":True}


@endpoint("POST","recover")
async def recover(request, db, studio, me):
    data = await payload(request)
    contact, value = contact_input(data)
    await studio.limit("recover:"+value,8,1800)
    code = string(data,"code",90,10)
    pw = string(data,"password",128,10,False)
    require(pw==data.get("repeat"),"Las contraseñas deben coincidir.")
    account = await row(db,f"SELECT id,recovery,telegram_id FROM lina_web.accounts WHERE {contact}=:value AND NOT blocked FOR UPDATE",value=value)
    recovery_ok = account and account["recovery"] and hmac.compare_digest(account["recovery"],digest(code))
    if not recovery_ok and account and account["telegram_id"]:
        recovery_ok = await scalar(db,"DELETE FROM lina_web.codes WHERE telegram_id=:tg AND token=:code AND expires>now() RETURNING telegram_id",
                                   tg=account["telegram_id"],code=digest(code.upper().replace("-","").replace(" ","")))
    require(recovery_ok, "Revisa el dato de registro y el código de recuperación.",403)
    await run(db,"UPDATE lina_web.accounts SET password=:pw,recovery=NULL WHERE id=:uid",uid=account["id"],pw=await password_hash(studio,pw))
    await run(db,"DELETE FROM lina_web.sessions WHERE account=:uid",uid=account["id"])
    await note(db,account["id"],"Se recuperó el acceso a tu cuenta.")
    return await new_session(db,account["id"])


@endpoint("GET","account","user")
async def dashboard(request, db, studio, me):
    uid = me["id"]
    orders = await rows(db,"""SELECT id,post,title,mxn,usd,stars,days,method,state,expires,created_at,telegram_access
        FROM lina_web.orders WHERE account=:uid ORDER BY id DESC LIMIT 150""",uid=uid)
    notes = await rows(db,"SELECT id,body,created_at,seen FROM lina_web.notes WHERE account=:uid ORDER BY id DESC LIMIT 100",uid=uid)
    briefs = await rows(db,"SELECT id,kind,body,post FROM lina_web.briefs WHERE account=:uid ORDER BY id DESC LIMIT 50",uid=uid)
    return {"me":me,"orders":orders,"notes":notes,"briefs":briefs}


@endpoint("POST","notes/read","user")
async def read_notes(request,db,studio,me):
    await run(db,"UPDATE lina_web.notes SET seen=true WHERE account=:uid AND NOT seen",uid=me["id"])
    return {"ok":True}


@endpoint("GET","chat","vip")
@endpoint("POST","chat","vip")
@endpoint("GET",r"admin/chat/{uid:\d+}","admin")
@endpoint("POST",r"admin/chat/{uid:\d+}","admin")
async def chat(request,db,studio,me):
    incoming = request.match_info.get("uid")
    uid = int(incoming) if incoming else me["id"]
    if incoming:
        require(await scalar(db,"SELECT id FROM lina_web.accounts WHERE id=:uid",uid=uid),"Usuario inexistente.",404)
    if request.method == "POST":
        await studio.limit(f'chat:{me["id"]}',24,60)
        body=string(await payload(request),"body",2400)
        await run(db,"INSERT INTO lina_web.chats(account,from_lina,body) VALUES(:uid,:admin,:body)",uid=uid,admin=bool(incoming),body=body)
        if incoming:
            await note(db,uid,"Lina respondió en tu chat privado.")
    return {"messages":await rows(db,"""SELECT * FROM (SELECT id,from_lina,body,created_at FROM lina_web.chats
        WHERE account=:uid ORDER BY id DESC LIMIT 120) recent ORDER BY id""",uid=uid)}


@endpoint("GET","admin/desk","admin")
async def admin_desk(request,db,studio,me):
    search = request.query.get("q","").strip()[:120]
    offset = min(1000000,int(request.query.get("offset","0"))) if request.query.get("offset","0").isdigit() else 0
    match = '%' + search + '%'
    users = await rows(db,f"""SELECT a.id,a.email,a.phone,a.country,a.alias,a.blocked,a.created_at,{EXPIRY} AS vip_until
        FROM lina_web.accounts a WHERE NOT a.staff AND COALESCE(a.email,'') NOT LIKE '%@closed.invalid'
        AND (a.email ILIKE :match OR a.phone ILIKE :match OR a.alias ILIKE :match) ORDER BY a.id DESC LIMIT 50 OFFSET :offset""",match=match,offset=offset)
    orders = await rows(db,"""SELECT o.id,o.title,o.method,o.state,o.mxn,o.usd,o.stars,o.proof,o.created_at,a.email,a.phone FROM lina_web.orders o
        JOIN lina_web.accounts a ON a.id=o.account WHERE o.state='review' ORDER BY o.id LIMIT 150""")
    briefs=await rows(db,"""SELECT b.id,b.kind,b.body,b.account,b.post,a.alias FROM lina_web.briefs b JOIN lina_web.accounts a ON a.id=b.account
        WHERE b.post IS NULL ORDER BY b.id LIMIT 150""")
    threads=await rows(db,"""SELECT DISTINCT ON (recent.account) recent.* FROM (
        SELECT DISTINCT ON(c.account) c.account,c.body,c.from_lina,c.id,a.alias FROM lina_web.chats c JOIN lina_web.accounts a ON a.id=c.account
        ORDER BY c.account,c.id DESC) recent ORDER BY recent.account""")
    threads.sort(key=lambda x:x["id"],reverse=True)
    return {"users":users,"orders":orders,"briefs":briefs,"threads":threads[:150]}


@endpoint("POST",r"admin/users/{uid:\d+}","admin")
async def admin_user(request,db,studio,me):
    uid=int(request.match_info["uid"])
    data=await payload(request)
    require(isinstance(data.get("blocked"),bool),"Estado inválido.")
    target=await row(db,"SELECT id,telegram_id,staff FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=uid)
    require(target,"Usuario inexistente.",404)
    role=await get_role(db,target["telegram_id"],studio.settings) if target["telegram_id"] else None
    require(uid!=me["id"] and not target["staff"] and role not in (Role.OWNER,Role.ADMIN,Role.SUPERVISOR),"Cuenta administrativa protegida.",403)
    await run(db,"UPDATE lina_web.accounts SET blocked=:value WHERE id=:uid",value=data["blocked"],uid=uid)
    if data["blocked"]:
        await run(db,"DELETE FROM lina_web.sessions WHERE account=:uid",uid=uid)
    return {"ok":True}
