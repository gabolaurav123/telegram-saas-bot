import re

from aiohttp import web

from .core import endpoint, note, require, row, run, scalar
from .editorial import can_view, get_post
from .photos import bitmap

CHUNK=256*1024
MAX_POST=64*1024*1024
MAX_PROOF=6*1024*1024


def detect(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4]==b"RIFF" and data[8:12]==b"WEBP":
        return "image/webp"
    if data[4:8]==b"ftyp" and data[8:12] in (b"isom",b"iso2",b"mp41",b"mp42",b"avc1",b"M4V ",b"dash",b"qt  ",b"MSNV"):
        return "video/mp4" if data[8:12]!=b"qt  " else "video/quicktime"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    return None


async def store_stream(db,reader,owner,purpose,maximum):
    first=await reader.read(CHUNK)
    # HTTP stream reads can be smaller than one complete signature.
    while first and len(first)<16:
        more=await reader.read(16-len(first))
        if not more:
            break
        first+=more
    mime=detect(first)
    require(mime and (purpose not in ("proof","preview") or mime.startswith("image/")),"Archivo no compatible. Usa JPG, PNG o WebP para las imágenes.",415)
    mid=await scalar(db,"INSERT INTO lina_web.media(owner,purpose,mime) VALUES(:uid,:purpose,:mime) RETURNING id",uid=owner,purpose=purpose,mime=mime)
    start=0
    chunk=bytearray(first)
    while chunk:
        while len(chunk)<CHUNK:
            more=await reader.read(CHUNK-len(chunk))
            if not more:
                break
            chunk.extend(more)
        require(start+len(chunk)<=maximum,"El archivo supera el tamaño permitido.",413)
        await run(db,"INSERT INTO lina_web.chunks(media,part,data) VALUES(:mid,:part,:data)",mid=mid,part=start//CHUNK,data=bytes(chunk))
        start+=len(chunk)
        chunk=bytearray(await reader.read(CHUNK))
    await run(db,"UPDATE lina_web.media SET size=:size WHERE id=:mid",size=start,mid=mid)
    return mid


@endpoint("POST","admin/upload","admin")
async def upload(request,db,studio,actor):
    purpose=request.query.get("purpose","post")
    require(purpose in ("post","preview"),"Uso de archivo inválido.")
    limit=MAX_PROOF if purpose=="preview" else MAX_POST
    require(not request.content_length or request.content_length<=limit,"El archivo supera el tamaño permitido.",413)
    mid=await store_stream(db,request.content,actor["id"],purpose,limit)
    return {"media":mid}


@endpoint("POST",r"orders/{oid:\d+}/proof","user")
async def proof(request,db,studio,actor):
    require(not request.content_length or request.content_length<=MAX_PROOF,"El comprobante supera 6 MB.",413)
    uid=actor["id"]
    order=await row(db,"SELECT id FROM lina_web.orders WHERE id=:oid AND account=:uid AND method IN ('bank','paypal') AND paypal_app IS NULL AND state='open' FOR UPDATE",
                    uid=uid,oid=int(request.match_info["oid"]))
    require(order,"Este pedido ya no acepta comprobantes.",409)
    await studio.limit(f"proof:{uid}",10,600)
    mid=await store_stream(db,request.content,uid,"proof",MAX_PROOF)
    await run(db,"UPDATE lina_web.orders SET proof=:mid,state='review' WHERE id=:oid",mid=mid,oid=order["id"])
    await note(db,uid,"Recibimos tu comprobante. Te avisaremos cuando se revise el pago.")
    return {"ok":True}


def byte_range(header,size):
    if not header:
        return 0,size-1,200
    match=re.fullmatch(r"bytes=(\d*)-(\d*)",header)
    if not match or not any(match.groups()):
        raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range":f"bytes */{size}"})
    a,b=match.groups()
    start=int(a) if a else max(0,size-int(b))
    end=min(int(b),size-1) if a and b else size-1
    if not (0<=start<=end<size):
        raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range":f"bytes */{size}"})
    return start,end,206


def photo_response(request,data,mime):
    start,end,status=byte_range(request.headers.get("Range"),len(data))
    headers={"Cache-Control":"private, no-store","Vary":"Cookie","Accept-Ranges":"bytes","X-Content-Type-Options":"nosniff"}
    if status==206:
        headers["Content-Range"]=f"bytes {start}-{end}/{len(data)}"
    return web.Response(body=data[start:end+1],content_type=mime,status=status,headers=headers)


@endpoint("GET",r"posts/{pid:\d+}/media")
@endpoint("GET",r"posts/{pid:\d+}/{preview:preview}")
@endpoint("GET",r"admin/orders/{oid:\d+}/proof","admin")
async def serve(request,db,studio,actor):
    if "oid" in request.match_info:
        mid=await scalar(db,"SELECT proof FROM lina_web.orders WHERE id=:oid",oid=int(request.match_info["oid"]))
    elif "preview" in request.match_info:
        post=await get_post(db,int(request.match_info["pid"]),actor)
        require(not post["removed"] and (post["published"] or actor and actor["admin"]),"Vista previa no disponible.",404)
        require(post["access"]=="paid","Vista previa no disponible.",404)
        mid=post["preview_media"] or post["media"]
        return photo_response(request,*await bitmap(db,studio,mid,"blur"))
    else:
        post=await get_post(db,int(request.match_info["pid"]),actor)
        if post["section"]=="galeria" and not can_view(post,actor):
            cover=await scalar(db,"SELECT value FROM lina_web.settings WHERE key='cover'")
            require(cover==str(post["id"]) and post["published"] and post["access"]=="public"
                    and not post["target"] and (post["mime"] or "").startswith("image/"),"Foto no disponible.",404)
        else:
            require(can_view(post,actor),"Desbloquea el contenido para verlo.",403)
        mid=post["media"]
        if mid and post["access"]=="paid" and post["purchase_id"] and (post["mime"] or "").startswith("image/"):
            kind="thumb" if request.query.get("vista")=="miniatura" else "full"
            return photo_response(request,*await bitmap(db,studio,mid,kind,post["purchase_id"]))
        if not mid and post["tg_file"]:
            require((post["tg_size"] or 0)<=20*1024*1024,"Este video se abre en el canal VIP.",413)
            # Cache privately in the same transaction, once per post and across replicas.
            mid=await scalar(db,"SELECT media FROM lina_web.posts WHERE id=:pid FOR UPDATE",pid=post["id"])
            if not mid:
                file=await studio.bot.get_file(post["tg_file"])
                stream=await studio.bot.download_file(file.file_path)
                class Reader:
                    async def read(self,n):
                        return stream.read(n)
                try:
                    mid=await store_stream(db,Reader(),None,"telegram",20*1024*1024)
                finally:
                    stream.close()
                await run(db,"UPDATE lina_web.posts SET media=:mid WHERE id=:pid",mid=mid,pid=post["id"])
    item=await row(db,"SELECT size,mime FROM lina_web.media WHERE id=:mid",mid=mid) if mid else None
    require(item and item["size"],"El archivo no está disponible.",404)
    size=item["size"]
    start,end,status=byte_range(request.headers.get("Range"),size)
    headers={"Content-Type":item["mime"],"Accept-Ranges":"bytes","Content-Length":str(end-start+1),
             "Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"}
    if status==206:
        headers["Content-Range"]=f"bytes {start}-{end}/{size}"
    response=web.StreamResponse(status=status,headers=headers)
    await response.prepare(request)
    for part in range(start//CHUNK,end//CHUNK+1):
        data=await scalar(db,"SELECT data FROM lina_web.chunks WHERE media=:mid AND part=:part",mid=mid,part=part)
        pos=part*CHUNK
        await response.write(data[max(0,start-pos):min(CHUNK,end-pos+1)])
    await response.write_eof()
    return response
