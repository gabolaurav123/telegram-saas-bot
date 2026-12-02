from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from .core import CENT, amount_for, endpoint, note, payload, pricing, require, row, rows, run, scalar, store_mxn_per_usd, string
from .photos import bitmap

POST_COLS = "p.id,p.section,p.access,p.title,p.body,p.teaser,p.preview_media,p.art,p.usd_price,p.mxn,p.target,p.published,p.removed,p.tg_chat,p.tg_message,p.tg_file,p.tg_type,p.tg_size,p.media,p.created_at"
POST_FROM = """ FROM lina_web.posts p LEFT JOIN lina_web.media m ON m.id=p.media """
POST_EXTRA = """,m.mime AS mime,
 (SELECT max(o.id) FROM lina_web.orders o WHERE o.account=:uid AND o.post=p.id AND o.state='paid') AS purchase_id,
 EXISTS(SELECT 1 FROM lina_web.hearts h WHERE h.post=p.id AND h.account=:uid) AS liked,
 (SELECT count(*) FROM lina_web.hearts h WHERE h.post=p.id) AS likes,
 (SELECT count(*) FROM lina_web.comments c WHERE c.post=p.id) AS comments"""
CATALOG_SECTIONS = ("blog","galeria","contenido","vip")


async def discard_unused_media(db,mid):
    if mid:
        await run(db,"""DELETE FROM lina_web.media m WHERE m.id=:mid AND m.purpose IN ('post','telegram','preview')
            AND NOT EXISTS(SELECT 1 FROM lina_web.posts WHERE media=m.id OR preview_media=m.id)
            AND NOT EXISTS(SELECT 1 FROM lina_web.orders WHERE proof=m.id)""",mid=mid)


async def get_post(db, pid, actor):
    post=await row(db,"SELECT "+POST_COLS+POST_EXTRA+POST_FROM+" WHERE p.id=:pid",pid=pid,uid=actor["id"] if actor else 0)
    admin=actor and actor["admin"]
    require(post and (not post["removed"] or post["purchase_id"]) and (admin or (post["published"] or post["purchase_id"]) and (not post["target"] or actor and post["target"]==actor["id"])),
            "Publicación no disponible.",404)
    return post


def can_view(post,actor):
    if post["section"]=="galeria":
        return bool(post["purchase_id"] or actor and actor["admin"])
    return bool((actor and actor["admin"]) or post["access"]=="public" or post["purchase_id"] or
                (post["access"]=="vip" and actor and actor["archive"]))


def present(post,actor,studio,plan):
    allowed=can_view(post,actor)
    pid=post["id"]
    mime=post["mime"] or post["tg_type"] or ""
    tg_only=bool(not post["media"] and post["tg_file"] and (post["tg_size"] or 0)>20*1024*1024)
    # Never use premium media as a public teaser.
    art=post["art"] if allowed else None
    url=f"/studio-api/posts/{pid}/media" if allowed and (post["media"] or post["tg_file"] and not tg_only) else None
    telegram=None
    if allowed and tg_only and str(post["tg_chat"]).startswith("-100"):
        telegram=f"https://t.me/c/{str(post['tg_chat'])[4:]}/{post['tg_message']}"
    result={key:post[key] for key in ("id","section","access","title","mxn","created_at","likes","liked","comments","published")}
    _,usd,stars=amount_for(post["mxn"],studio,plan,post["usd_price"])
    has_preview=post["preview_media"] or post["media"] and mime.startswith("image/")
    result.update(body=post["body"] if allowed else "",teaser=post["teaser"],
                  preview_url=f"/studio-api/posts/{pid}/preview" if post["access"]=="paid" and has_preview and not post["removed"] else None,
                  allowed=allowed,owned=bool(post["purchase_id"]),purchase_id=post["purchase_id"],art=art,
                  url=url,mime=mime,telegram=telegram,usd=usd,stars=stars,personal=bool(post["target"]))
    if actor and actor["admin"]:
        result.update(target=post["target"],usd_price=post["usd_price"],custom_preview=bool(post["preview_media"]))
    return result


@endpoint("GET","posts")
async def catalog(request,db,studio,actor):
    plan,_=await pricing(db,studio)
    section=request.query.get("section","all")
    require(section=="all" or section in CATALOG_SECTIONS,"Sección inválida.")
    uid=actor["id"] if actor else 0
    admin=bool(actor and actor["admin"] and request.query.get("manage")=="1")
    storefront=request.query.get("store")=="1"
    kind=request.query.get("format","all")
    require(kind in ("all","photo","video"),"Formato no disponible.")
    before=request.query.get("before","")
    cursor=int(before) if before.isdigit() and len(before)<=18 else 2**63-1
    result=await rows(db,"SELECT "+POST_COLS+POST_EXTRA+POST_FROM+"""
        WHERE NOT p.removed AND (:all OR p.section=:section) AND (p.published OR :admin OR EXISTS(SELECT 1 FROM lina_web.orders o WHERE o.account=:uid AND o.post=p.id AND o.state='paid'))
        AND (p.target IS NULL OR p.target=:uid OR :admin) AND p.id<:cursor
        AND (p.section<>'galeria' OR :admin)
        AND (NOT :store OR (p.section='contenido' AND p.target IS NULL AND (p.published OR :admin)))
        AND (:kind='all' OR (:kind='photo' AND m.mime LIKE 'image/%') OR (:kind='video' AND m.mime LIKE 'video/%'))
        AND (p.section<>'vip' OR :vip OR :admin) ORDER BY p.id DESC LIMIT 31""",
        uid=uid,section=section,all=section=="all",admin=admin,cursor=cursor,vip=bool(actor and actor["archive"]),store=storefront,kind=kind)
    return {"posts":[present(p,actor,studio,plan) for p in result[:30]],"next":result[29]["id"] if len(result)>30 else None}


@endpoint("GET","account/purchases","user")
async def purchased(request,db,studio,actor):
    before=request.query.get("before","")
    require(not before or (before.isdigit() and len(before)<=18),"Página inválida.")
    result=await rows(db,"SELECT "+POST_COLS+POST_EXTRA+POST_FROM+"""
        JOIN (SELECT post,max(id) AS last_order FROM lina_web.orders
              WHERE account=:uid AND state='paid' AND post IS NOT NULL GROUP BY post) bought ON bought.post=p.id
        WHERE bought.last_order<:cursor AND (p.target IS NULL OR p.target=:uid)
        ORDER BY bought.last_order DESC LIMIT 31""",uid=actor["id"],cursor=int(before) if before else 2**63-1)
    base,_=await pricing(db,studio)
    return {"posts":[present(p,actor,studio,base) for p in result[:30]],"next":result[29]["purchase_id"] if len(result)>30 else None}


@endpoint("GET",r"posts/{pid:\d+}")
async def detail(request,db,studio,actor):
    post=await get_post(db,int(request.match_info["pid"]),actor)
    if post["section"]=="galeria" and not can_view(post,actor):
        return {"redirect":"/contenido"}
    require(post["section"]!="vip" or can_view(post,actor),"Necesitas un VIP activo.",403)
    plan,_=await pricing(db,studio)
    comments=await rows(db,"""SELECT c.id,c.body,c.created_at,a.alias FROM lina_web.comments c JOIN lina_web.accounts a ON a.id=c.account
        WHERE c.post=:pid AND NOT a.blocked ORDER BY c.id DESC LIMIT 100""",pid=post["id"]) if can_view(post,actor) else []
    return {"post":present(post,actor,studio,plan),"comments":comments}


@endpoint("POST",r"posts/{pid:\d+}/interact","user")
async def interact(request,db,studio,actor):
    pid=int(request.match_info["pid"])
    post=await get_post(db,pid,actor)
    require(can_view(post,actor),"Desbloquea la publicación para participar.",403)
    data=await payload(request)
    uid=actor["id"]
    await studio.limit(f"interact:{uid}",30,60)
    if data.get("action")=="like":
        if data.get("liked") is True:
            await run(db,"INSERT INTO lina_web.hearts(post,account) VALUES(:pid,:uid) ON CONFLICT DO NOTHING",pid=pid,uid=uid)
        else:
            await run(db,"DELETE FROM lina_web.hearts WHERE post=:pid AND account=:uid",pid=pid,uid=uid)
    elif data.get("action")=="comment":
        await run(db,"INSERT INTO lina_web.comments(post,account,body) VALUES(:pid,:uid,:body)",pid=pid,uid=uid,body=string(data,"body",900))
    elif data.get("action")=="moderate":
        require(actor["admin"],"Acceso reservado.",403)
        await run(db,"DELETE FROM lina_web.comments WHERE id=:cid AND post=:pid",cid=int(data.get("comment") or 0),pid=pid)
    else:
        require(False,"Acción inválida.")
    return {"ok":True}


@endpoint("POST","briefs","user")
async def new_brief(request,db,studio,actor):
    data=await payload(request)
    kind=data.get("kind")
    require(kind in ("Fotografía","Video"),"Selecciona el tipo de encargo.")
    await studio.limit(f'brief:{actor["id"]}',8,86400)
    await run(db,"INSERT INTO lina_web.briefs(account,kind,body) VALUES(:uid,:kind,:body)",
              uid=actor["id"],kind=kind,body=string(data,"body",1800,5))
    await note(db,actor["id"],"Tu encargo llegó al estudio. Recibirás una notificación cuando Lina prepare tu propuesta.")
    return {"ok":True}


def product_price(value, currency):
    try:
        amount=Decimal(str(value))
        valid=amount.is_finite() and 0<amount<=100000 and amount==amount.quantize(CENT)
    except (InvalidOperation, ValueError):
        valid=False
    require(valid,f"Escribe un precio en {currency} entre 0.01 y 100,000 con hasta dos decimales.")
    return amount.quantize(CENT)


async def post_prices(data, original, db, studio):
    if "mxn" in data:
        # Existing clients can supply their already agreed fixed pair.
        mxn=product_price(data["mxn"],"MXN")
        usd=data.get("usd_price",original["usd_price"] if original else None)
        return mxn,product_price(usd,"USD") if usd not in (None,"") else None
    if "usd_price" not in data and original and original["access"]=="paid":
        return original["mxn"],original["usd_price"]
    usd=product_price(data.get("usd_price"),"USD")
    plan,_=await pricing(db,studio)
    rate=store_mxn_per_usd(plan)
    require(rate,"La conversión a pesos no está disponible. Vuelve a intentar en unos minutos.",503)
    mxn=(usd*rate).quantize(CENT,rounding=ROUND_HALF_UP)
    require(0<mxn<=100000,"El precio convertido debe estar entre $0.01 y $100,000 MXN.")
    if "quoted_mxn" in data:
        require(mxn==product_price(data["quoted_mxn"],"MXN"),"La conversión cambió. Revisa el importe en pesos y guarda de nuevo.",409)
    return mxn,usd


@endpoint("POST","admin/posts","admin")
@endpoint("POST",r"admin/posts/{pid:\d+}","admin")
async def edit(request,db,studio,actor):
    data=await payload(request)
    pid=int(request.match_info.get("pid",0))
    if pid:
        await run(db,"SELECT id FROM lina_web.posts WHERE id=:pid FOR UPDATE",pid=pid)
    original=await get_post(db,pid,actor) if pid else None
    section=data.get("section")
    require(section in CATALOG_SECTIONS,"Elige una sección.")
    access={"vip":"vip","contenido":"paid"}.get(section,"public")
    mxn,usd_price=await post_prices(data,original,db,studio) if access=="paid" else (Decimal(0),None)
    remove_file=data.get("remove_file") is True
    require(not remove_file or not data.get("media"),"Elige reemplazar o quitar el archivo.")
    media=int(data.get("media") or 0) or (original["media"] if original and not remove_file else None)
    if media and (not original or original["media"]!=media):
        require(await scalar(db,"SELECT id FROM lina_web.media WHERE id=:mid AND purpose='post' AND owner=:uid",
                             mid=media,uid=actor["id"]),"Archivo no disponible.")
    target=int(data.get("target") or 0) or None
    brief_id=int(data.get("brief") or 0)
    if brief_id:
        brief=await row(db,"SELECT account,post FROM lina_web.briefs WHERE id=:bid FOR UPDATE",bid=brief_id)
        require(brief and not brief["post"],"El encargo ya fue atendido.")
        target=brief["account"]
    if target:
        require(access=="paid" and await scalar(db,"SELECT id FROM lina_web.accounts WHERE id=:uid",uid=target),"Destinatario inválido.")
    if original and (original["target"] or original["access"]!="public"):
        require(original["access"]==access and original["target"]==target,"Crea una publicación nueva para cambiar el público de un archivo protegido.")
    published=data.get("published") is True
    if access=="paid" and published:
        require(media,"Sube el archivo que recibirá el comprador.")
    previous_preview=original["preview_media"] if original else None
    preview=None if access!="paid" or data.get("remove_preview") is True else previous_preview
    if data.get("preview"):
        preview=data["preview"]
        require(type(preview) is int and access=="paid" and not data.get("remove_preview") and await scalar(db,
            "SELECT id FROM lina_web.media WHERE id=:id AND purpose='preview' AND owner=:uid AND mime LIKE 'image/%'",
            id=preview,uid=actor["id"]),"Sube una imagen independiente como vista previa.")
    if access=="paid" and published:
        photo_mime=await scalar(db,"SELECT mime FROM lina_web.media WHERE id=:id",id=media)
        if photo_mime and photo_mime.startswith("image/"):
            await bitmap(db,studio,media,"blur")
        if preview:
            await bitmap(db,studio,preview,"blur")
    teaser=string(data,"teaser",1200,0) if "teaser" in data else (original["teaser"] if original else "")
    if original and original["access"]=="paid" and remove_file:
        require(not await scalar(db,"SELECT id FROM lina_web.orders WHERE post=:pid AND state IN ('paid','review','charging') LIMIT 1",pid=pid),
                "Hay compradores de esta pieza. Puedes reemplazar su archivo o retirar la publicación.",409)
    fields=dict(section=section,access=access,title=string(data,"title",150),body=string(data,"body",12000,0),
                usd_price=usd_price,mxn=mxn if access=="paid" else Decimal(0),target=target,media=media,published=published,preview=preview,teaser=teaser if access=="paid" else "")
    if pid:
        await run(db,"""UPDATE lina_web.posts SET section=:section,access=:access,title=:title,body=:body,
            usd_price=:usd_price,mxn=:mxn,target=:target,media=:media,published=:published,preview_media=:preview,teaser=:teaser WHERE id=:pid""",pid=pid,**fields)
        if previous_preview!=preview:
            await discard_unused_media(db,previous_preview)
        if remove_file or data.get("media"):
            await run(db,"UPDATE lina_web.posts SET art=NULL,tg_file=NULL,tg_type=NULL,tg_size=NULL WHERE id=:pid",pid=pid)
            if media!=original["media"]:
                await discard_unused_media(db,original["media"])
    else:
        pid=await scalar(db,"""INSERT INTO lina_web.posts(section,access,title,body,usd_price,mxn,target,media,published,preview_media,teaser)
            VALUES(:section,:access,:title,:body,:usd_price,:mxn,:target,:media,:published,:preview,:teaser) RETURNING id""",**fields)
    if brief_id:
        await run(db,"UPDATE lina_web.briefs SET post=:pid WHERE id=:bid",pid=pid,bid=brief_id)
    if target and published:
        await note(db,target, "Tu contenido personalizado está disponible en Contenido: "+fields["title"])
    return {"id":pid}


@endpoint("POST",r"admin/posts/{pid:\d+}/remove","admin")
async def remove_post(request,db,studio,actor):
    pid=int(request.match_info["pid"])
    deleted=await row(db,"UPDATE lina_web.posts SET removed=true,published=false WHERE id=:pid AND NOT removed RETURNING id,media,preview_media",pid=pid)
    require(deleted,"Publicación inexistente.",404)
    if deleted["preview_media"]:
        await run(db,"UPDATE lina_web.posts SET preview_media=NULL WHERE id=:pid",pid=pid)
        await discard_unused_media(db,deleted["preview_media"])
    await run(db,"DELETE FROM lina_web.settings WHERE key='cover' AND value=:pid",pid=str(pid))
    await run(db,"UPDATE lina_web.orders SET state='cancelled' WHERE post=:pid AND state='open' AND paypal_order IS NULL",pid=pid)
    retained=await scalar(db,"""SELECT id FROM lina_web.orders WHERE post=:pid AND (state IN ('paid','review','charging')
        OR state='open' AND paypal_order IS NOT NULL) LIMIT 1""",pid=pid)
    if not retained:
        await run(db,"UPDATE lina_web.posts SET media=NULL,art=NULL,tg_file=NULL,tg_type=NULL,tg_size=NULL,body='' WHERE id=:pid",pid=pid)
        await discard_unused_media(db,deleted["media"])
    return {"ok":True}


@endpoint("POST","admin/plan","admin")
async def edit_plan(request,db,studio,actor):
    body=string(await payload(request),"description",2000,0)
    await run(db,"INSERT INTO lina_web.settings(key,value) VALUES('plan_description',:body) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value",body=body)
    return {"ok":True}


@endpoint("POST",r"admin/posts/{pid:\d+}/cover","admin")
async def choose_cover(request,db,studio,actor):
    post=await get_post(db,int(request.match_info["pid"]),actor)
    require(post["published"] and not post["target"] and post["access"]=="public" and
            (post["mime"] or "").startswith("image/"),
            "La portada debe ser una fotografía publicada y pública.")
    await run(db,"INSERT INTO lina_web.settings(key,value) VALUES('cover',:val) ON CONFLICT(key) DO UPDATE SET value=excluded.value",val=str(post["id"]))
    return {"ok":True}
