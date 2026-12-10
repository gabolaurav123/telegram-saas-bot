"""Directorio comercial del equipo, disponible exclusivamente tras abrir Administración → Web."""
import hashlib
import ipaddress
import json
import re
import unicodedata
from urllib.parse import quote, urlencode, urlsplit

from .core import endpoint, payload, require, row, run
from .creators import form_text, iso_day, query_number, require_web

GROUPS = ("Creadores", "Agencias")
CHANNELS = ("Correo", "Telegram", "WhatsApp")
STATES = ("Pendiente", "En conversación", "Seguimiento", "Sin interés", "No contactar")
TEXT_LIMITS = {"nombre":160, "organizacion":180, "tipo":100, "pais":100, "nicho":400, "motivo":1600,
               "canal":15, "destino":254, "fuente":2048, "perfil":2048, "idioma":50, "segmento":160,
               "asunto":250, "mensaje":2400, "grupo":20, "prioridad":80}
REQUIRED = {"nombre", "canal", "destino", "fuente", "grupo", "segmento", "mensaje"}
FIELDS = (*TEXT_LIMITS, "id", "verificado", "orden", "score", "busqueda")
MAX_BATCH = 400


def fold(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(c))


def website(value):
    try:
        link = urlsplit(value)
        host = link.hostname or ""
        valid = (link.scheme in ("https", "http") and host and "." in host and link.username is None and
                 link.password is None and link.port != 0 and
                 not re.search(r"[\s\\]", value) and not host.endswith((".local", ".localhost", ".internal")))
        if valid:
            try:
                valid = ipaddress.ip_address(host).is_global
            except ValueError:
                valid = bool(re.fullmatch(r"[A-Za-z0-9.-]+", host.encode("idna").decode()) and not host.endswith("."))
    except (ValueError, UnicodeError):
        valid = False
    require(valid, "Indica una URL pública válida para la fuente o el perfil.")


def address(channel, value):
    if channel == "Telegram":
        value = value.removeprefix("@")
        valid = re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", value)
    elif channel == "WhatsApp":
        value = value.removeprefix("+")
        valid = re.fullmatch(r"[1-9][0-9]{7,14}", value)
    else:
        value = value.lower()
        valid = re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", value)
    require(valid, "Revisa el destinatario del canal de contacto.")
    return value


def prepared_link(entry):
    channel, target = entry["canal"], entry["destino"]
    if channel == "Correo":
        subject = entry["asunto"] or "Una demo de Telegram"
        return "mailto:"+quote(target,safe="@.+-_")+"?"+urlencode({"subject":subject,"body":entry["mensaje"]},quote_via=quote)
    base = "https://t.me/" if channel=="Telegram" else "https://wa.me/"
    return base+target+"?"+urlencode({"text":entry["mensaje"]},quote_via=quote)


def prepare(data, position):
    require(isinstance(data, dict), "Cada fila debe ser un registro.")
    item = {key:form_text(data, key, size, int(key in REQUIRED)) for key,size in TEXT_LIMITS.items()}
    for key,value in item.items():
        allowed_controls = "\n\t" if key=="mensaje" else ""
        require(not any(unicodedata.category(c) in ("Cc","Cs") and c not in allowed_controls for c in value),
                "Hay caracteres de control en la ficha.")
    require(item["grupo"] in GROUPS and item["canal"] in CHANNELS, "Revisa el grupo o el canal.")
    website(item["fuente"])
    if item["perfil"]:
        website(item["perfil"])
    item["destino"] = address(item["canal"], item["destino"])
    identity = hashlib.sha256((item["canal"]+item["destino"]).encode()).hexdigest()[:12]
    require(data.get("id",identity)==identity, "El identificador no coincide con el destinatario.")
    item["id"] = identity
    for key,default in (("orden",position),("score",0)):
        number = data.get(key, default)
        require(type(number) is int and (1 if key=="orden" else 0)<=number<=1000000, "Revisa el orden y el puntaje.")
        item[key] = number
    verified = data.get("verificado")
    item["verificado"] = iso_day(verified).isoformat() if verified not in ("",None) else None
    item["busqueda"] = fold(" ".join(item[k] for k in ("nombre","organizacion","pais","nicho","motivo","destino","segmento")))
    return item


@endpoint("POST", "admin/web/prospects/import", "admin")
async def import_prospects(request, db, studio, actor):
    await require_web(request, db)
    data = await payload(request, maximum=3_000_000)
    batch = data.get("rows")
    require(isinstance(batch, list) and 1<=len(batch)<=MAX_BATCH, "Importa entre 1 y 400 filas por vez.")
    entries = [prepare(item,index) for index,item in enumerate(batch,1)]
    require(len({(item["canal"],item["destino"].lower()) for item in entries})==len(entries),
            "Hay destinatarios repetidos en la importación.")
    columns = ", ".join(FIELDS)
    types = {"orden":"integer", "score":"integer", "verificado":"date"}
    fields = ", ".join(name+" "+types.get(name,"text") for name in FIELDS)
    # Update descriptive data only. The stored identifier and the team's follow-up survive every import.
    update = ", ".join(name+"=EXCLUDED."+name for name in FIELDS if name!="id")
    await run(db, f"""INSERT INTO lina_web.creator_prospects ({columns})
        SELECT {columns} FROM jsonb_to_recordset(CAST(:entries AS jsonb)) AS record({fields})
        ORDER BY canal,lower(destino)
        ON CONFLICT (canal,lower(destino)) DO UPDATE SET {update}""", entries=json.dumps(entries,ensure_ascii=False))
    return {"imported":len(entries)}


@endpoint("GET", "admin/web/prospects", "admin")
async def directory(request, db, studio, actor):
    await require_web(request, db)
    filters = {k:form_text(request.query,k,160) for k in ("grupo","segmento","canal","estado","q")}
    for key,options in (("grupo",GROUPS),("canal",CHANNELS),("estado",STATES)):
        require(not filters[key] or filters[key] in options, "Filtro de directorio desconocido.")
    page, size = query_number(request,"page",1), query_number(request,"page_size",25)
    require(1<=page<=1_000_000 and 1<=size<=100, "Página o tamaño inválido.")
    filters["q"] = fold(filters["q"])
    where = " AND ".join(f"(:{key}='' OR {key}=:{key})" for key in ("grupo","segmento","canal","estado"))
    ordered = "grupo DESC,orden,id"
    report = await row(db,f"""WITH matches AS (
        SELECT * FROM lina_web.creator_prospects WHERE {where} AND strpos(busqueda,:q)>0
    ), page_rows AS (
        SELECT * FROM matches ORDER BY {ordered} LIMIT :size OFFSET :offset
    ), group_rows AS (
        SELECT segmento,canal FROM lina_web.creator_prospects WHERE :grupo='' OR grupo=:grupo
    )
    SELECT (SELECT count(*) FROM matches) AS total,
        COALESCE((SELECT jsonb_agg(to_jsonb(p)-'busqueda'-'estado_por'-'estado_fecha' ORDER BY {ordered})
            FROM page_rows p),'[]'::jsonb) AS rows,
        (SELECT count(*) FROM lina_web.creator_prospects WHERE grupo='Creadores') AS people,
        (SELECT count(*) FROM lina_web.creator_prospects WHERE grupo='Agencias') AS agencies,
        ARRAY(SELECT DISTINCT segmento FROM group_rows ORDER BY segmento) AS segments,
        ARRAY(SELECT DISTINCT canal FROM group_rows ORDER BY canal) AS channels""", **filters,size=size,offset=(page-1)*size)
    for item in report["rows"]:
        item["enlace"] = prepared_link(item)
    return {"rows":report["rows"], "total":report["total"], "page":page, "page_size":size,
            "counts":{"Creadores":report["people"],"Agencias":report["agencies"]},
            "options":{"grupos":GROUPS,"segmentos":report["segments"],"canales":report["channels"],"estados":STATES}}


@endpoint("POST", r"admin/web/prospects/{pid:[a-f0-9]+}/status", "admin")
async def change_status(request, db, studio, actor):
    await require_web(request, db)
    pid = request.match_info["pid"]
    data = await payload(request)
    state,revision = data.get("estado"),data.get("revision")
    require(state in STATES and type(revision) is int and 0<revision<2**31, "Revisa el estado y la versión de la ficha.")
    current = await row(db,"SELECT id,estado,revision FROM lina_web.creator_prospects WHERE id=:id FOR UPDATE",id=pid)
    require(current, "El contacto no está disponible.", 404)
    if state==current["estado"]:
        return current
    require(revision==current["revision"], "Otra persona actualizó esta ficha. Carga su estado antes de guardar.", 409)
    return await row(db,"""UPDATE lina_web.creator_prospects SET estado=:state,revision=revision+1,
        estado_por=:actor,estado_fecha=now() WHERE id=:id RETURNING id,estado,revision""",
        id=pid, state=state, actor=actor["id"])
