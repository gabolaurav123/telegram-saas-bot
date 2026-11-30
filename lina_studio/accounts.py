import asyncio
import hashlib
import hmac
import re
import secrets

from app.models.enums import Role
from app.services.admins import get_role

from .core import COOKIE, EXPIRY, answer, digest, endpoint, note, payload, pricing, require, row, rows, run, scalar, string

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
DUMMY = "00"*16 + "$" + "00"*32


async def password_hash(studio, password, salt=None):
    salt = salt or secrets.token_hex(16)
    async with studio.hash_slots:
        value = await asyncio.to_thread(hashlib.scrypt, password.encode(), salt=bytes.fromhex(salt),
                                        n=32768, r=8, p=1, maxmem=64*1024*1024, dklen=32)
    return salt + "$" + value.hex()


def email_input(data):
    email = string(data, "email", 254, 3).casefold()
    require(EMAIL.fullmatch(email), "Revisa el correo electrónico.")
    return email


async def new_session(db, uid, data=None):
    token = secrets.token_urlsafe(32)
    await run(db, "INSERT INTO lina_web.sessions(token,account,expires) VALUES(:token,:uid,now()+interval '30 days')",
              token=digest(token), uid=uid)
    response = answer(data or {"ok":True})
    response.set_cookie(COOKIE,token,max_age=30*86400,secure=True,httponly=True,samesite="Lax",path="/")
    return response


@endpoint("GET","home")
async def home(request, db, studio, me):
    plan,_ = await pricing(db,studio)
    cover=await row(db,"""SELECT p.id,p.title,p.art,p.media FROM lina_web.settings s JOIN lina_web.posts p ON s.value=CAST(p.id AS text)
        LEFT JOIN lina_web.media m ON m.id=p.media WHERE s.key='cover' AND p.published AND p.access='public'
        AND p.target IS NULL AND (m.mime LIKE 'image/%' OR p.media IS NULL AND p.art IS NOT NULL)""")
    if cover:
        cover["url"]=f"/studio-api/posts/{cover['id']}/media" if cover.pop("media") else None
    return {"me":me, "plan":plan, "bot":studio.username,"cover":cover}


@endpoint("GET","health")
async def health(request, db, studio, me):
    sources=await scalar(db,"""SELECT (SELECT count(*) FROM channels c JOIN plan_channels pc ON pc.channel_id=c.id WHERE pc.plan_id=1 AND c.is_active)
        + (SELECT count(*) FROM groups g JOIN plan_groups pg ON pg.group_id=g.id WHERE pg.plan_id=1 AND g.is_active)""")
    return {"ok":True,"vip_sources":sources}


@endpoint("POST","register")
async def register(request, db, studio, me):
    data = await payload(request)
    email = email_input(data)
    await studio.limit("register:"+email, 5, 3600)
    await studio.limit("register:all", 120, 600)
    pw = string(data,"password",128,10,False)
    require(pw == data.get("repeat"), "Las contraseñas deben coincidir.")
    hashed = await password_hash(studio,pw)
    # Public byline is intentionally unrelated to the email address.
    alias = "Lectura " + secrets.token_hex(3)
    uid = await scalar(db, """INSERT INTO lina_web.accounts(email,password,alias) VALUES(:email,:pw,:alias)
        ON CONFLICT(email) DO NOTHING RETURNING id""", email=email, pw=hashed, alias=alias)
    require(uid, "Ese correo ya está registrado. Puedes iniciar sesión o recuperar tu acceso.", 409)
    await note(db, uid, "Bienvenido al estudio. Puedes elegir tu nombre público en Mi cuenta.")
    return await new_session(db,uid)


@endpoint("POST","login")
async def login(request, db, studio, me):
    data = await payload(request)
    email = email_input(data)
    pw = string(data,"password",128,1,False)
    await studio.limit("login:"+email, 14, 600)
    await studio.limit("login:all", 360, 60)
    account = await row(db, "SELECT id,password,blocked FROM lina_web.accounts WHERE email=:email", email=email)
    stored = account["password"] if account else DUMMY
    candidate = await password_hash(studio,pw,stored.split("$")[0])
    require(hmac.compare_digest(stored,candidate) and account and not account["blocked"], "Correo o contraseña incorrectos, o cuenta bloqueada.", 401)
    return await new_session(db,account["id"])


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
            require(not me["admin"] and data.get("confirm")==me["email"],"Confirma el correo de la cuenta que deseas cerrar.",403)
            unresolved=await scalar(db,"SELECT id FROM lina_web.orders WHERE account=:uid AND state IN ('charging','review') LIMIT 1",uid=uid)
            require(not unresolved,"Tu cuenta tiene pagos en proceso. Espera a que se resuelvan.",409)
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
                await run(db,"""UPDATE lina_web.accounts SET blocked=true,email=:redacted,alias='Cuenta cerrada',password='',telegram_id=NULL,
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
    email = email_input(data)
    await studio.limit("recover:"+email,8,1800)
    code = string(data,"code",90,10)
    pw = string(data,"password",128,10,False)
    require(pw==data.get("repeat"),"Las contraseñas deben coincidir.")
    account = await row(db,"SELECT id,recovery,telegram_id FROM lina_web.accounts WHERE email=:email AND NOT blocked FOR UPDATE",email=email)
    recovery_ok = account and account["recovery"] and hmac.compare_digest(account["recovery"],digest(code))
    if not recovery_ok and account and account["telegram_id"]:
        recovery_ok = await scalar(db,"DELETE FROM lina_web.codes WHERE telegram_id=:tg AND token=:code AND expires>now() RETURNING telegram_id",
                                   tg=account["telegram_id"],code=digest(code.upper().replace("-","").replace(" ","")))
    require(recovery_ok, "El correo o el código de recuperación son incorrectos.",403)
    await run(db,"UPDATE lina_web.accounts SET password=:pw,recovery=NULL WHERE id=:uid",uid=account["id"],pw=await password_hash(studio,pw))
    await run(db,"DELETE FROM lina_web.sessions WHERE account=:uid",uid=account["id"])
    await note(db,account["id"],"Se recuperó el acceso a tu cuenta.")
    return await new_session(db,account["id"])


@endpoint("GET","account","user")
async def dashboard(request, db, studio, me):
    uid = me["id"]
    orders = await rows(db,"""SELECT id,post,title,mxn,usd,stars,days,method,state,expires,created_at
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
    users = await rows(db,f"""SELECT a.id,a.email,a.alias,a.blocked,a.created_at,{EXPIRY} AS vip_until
        FROM lina_web.accounts a WHERE a.email ILIKE :match OR a.alias ILIKE :match ORDER BY a.id DESC LIMIT 50 OFFSET :offset""",match=match,offset=offset)
    orders = await rows(db,"""SELECT o.id,o.title,o.method,o.state,o.mxn,o.usd,o.stars,o.proof,o.created_at,a.email FROM lina_web.orders o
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
    target=await row(db,"SELECT id,telegram_id FROM lina_web.accounts WHERE id=:uid FOR UPDATE",uid=uid)
    require(target,"Usuario inexistente.",404)
    role=await get_role(db,target["telegram_id"],studio.settings) if target["telegram_id"] else None
    require(uid!=me["id"] and role not in (Role.OWNER,Role.ADMIN,Role.SUPERVISOR),"Cuenta administrativa protegida.",403)
    await run(db,"UPDATE lina_web.accounts SET blocked=:value WHERE id=:uid",value=data["blocked"],uid=uid)
    if data["blocked"]:
        await run(db,"DELETE FROM lina_web.sessions WHERE account=:uid",uid=uid)
    return {"ok":True}
