import hmac
import os
import re
import secrets
import time

from .core import EXPIRY, digest, endpoint, payload, require, row, rows, run


SECTIONS={"inicio","galeria","blog","contenido","comprados","vip","planes","publicacion","comprar","pedido","acceso","cuenta","encargo","creadoras"}


def edge_country(request):
    code=request.headers.get("X-Lina-Country","")
    stamp=request.headers.get("X-Lina-Geo-Time","")
    signature=request.headers.get("X-Lina-Geo-Signature","")
    secret=os.environ.get("LINA_ADMIN_PASSWORD","")
    if not secret or not re.fullmatch("[A-Z]{2}",code) or not re.fullmatch("[0-9]{10}",stamp) or abs(time.time()-int(stamp))>120:
        return None
    expected=hmac.new(secret.encode(),f"geo-v1:{stamp}:{code}".encode(),"sha256").hexdigest()
    return code if hmac.compare_digest(expected,signature) else None


@endpoint("POST","visit")
async def visit(request,db,studio,actor):
    data=await payload(request)
    visitor=data.get("visitor")
    section=data.get("section")
    require(isinstance(visitor,str) and re.fullmatch("[a-f0-9]{32}",visitor) and isinstance(section,str) and section in SECTIONS,"Vista no válida.")
    country=edge_country(request)
    if not country or actor and actor["admin"]:
        return {"ok":True}
    await studio.limit("view:"+visitor,160,600)
    await run(db,"""INSERT INTO lina_web.visits AS v(day,visitor,section,country) VALUES((now() AT TIME ZONE 'UTC')::date,:visitor,:section,:country)
        ON CONFLICT(day,visitor,section) DO UPDATE SET views=v.views+1,country=CASE WHEN v.country='ZZ' THEN excluded.country ELSE v.country END""",
        visitor=digest(visitor),section=section,country=country)
    previous=data.get("previous")
    if isinstance(previous,str) and previous in SECTIONS and previous!=section:
        await run(db,"""INSERT INTO lina_web.traffic_paths AS p(day,origin,destination)
            VALUES((now() AT TIME ZONE 'UTC')::date,:origin,:destination)
            ON CONFLICT(day,origin,destination) DO UPDATE SET moves=p.moves+1""",origin=previous,destination=section)
    if secrets.randbelow(80)==0:
        await run(db,"DELETE FROM lina_web.visits WHERE day<(now() AT TIME ZONE 'UTC')::date-89")
        await run(db,"DELETE FROM lina_web.traffic_paths WHERE day<(now() AT TIME ZONE 'UTC')::date-89")
    return {"ok":True}


@endpoint("GET","admin/stats","admin")
async def stats(request,db,studio,actor):
    days=request.query.get("days","30")
    require(days in ("7","30","90"),"Periodo no válido.")
    days=int(days)
    valid="NOT a.staff AND COALESCE(a.email,'') NOT LIKE '%@closed.invalid'"
    utc_day="(now() AT TIME ZONE 'UTC')::date"
    since=f"({utc_day}-CAST(:days AS integer)+1)"
    metrics=await row(db,f"""SELECT
        (SELECT count(*) FROM lina_web.accounts a WHERE {valid}) AS registered,
        (SELECT count(*) FROM lina_web.accounts a WHERE {valid} AND NOT a.blocked AND ({EXPIRY})>now()) AS vip,
        (SELECT count(*) FROM lina_web.orders WHERE state='review') AS pending,
        (SELECT count(*) FROM lina_web.orders WHERE state='paid' AND (paid_at AT TIME ZONE 'UTC')::date>={since}) AS paid,
        (SELECT count(DISTINCT visitor) FROM lina_web.visits WHERE day>={since}) AS sessions,
        (SELECT COALESCE(sum(views),0) FROM lina_web.visits WHERE day>={since}) AS views,
        (SELECT count(*) FROM lina_web.accounts a WHERE {valid} AND (a.created_at AT TIME ZONE 'UTC')::date>={since}) AS new""",days=days)
    daily=await rows(db,f"""WITH dates AS (SELECT {utc_day}-i AS day FROM generate_series(0,CAST(:days AS integer)-1) i),
        v AS (SELECT day,sum(views) AS views,count(DISTINCT visitor) AS sessions FROM lina_web.visits WHERE day>={since} GROUP BY day),
        r AS (SELECT (a.created_at AT TIME ZONE 'UTC')::date AS day,count(*) AS registrations FROM lina_web.accounts a WHERE {valid} GROUP BY 1)
        SELECT d.day,COALESCE(v.views,0) AS views,COALESCE(v.sessions,0) AS sessions,COALESCE(r.registrations,0) AS registrations
        FROM dates d LEFT JOIN v USING(day) LEFT JOIN r USING(day) ORDER BY d.day""",days=days)
    countries=await rows(db,f"""WITH v AS (SELECT country,sum(views) AS views FROM lina_web.visits WHERE day>={since} GROUP BY country),
        r AS (SELECT COALESCE(a.country,'ZZ') AS country,count(*) AS registrations FROM lina_web.accounts a WHERE {valid}
        AND (a.created_at AT TIME ZONE 'UTC')::date>={since} GROUP BY 1)
        SELECT country,COALESCE(views,0) AS views,COALESCE(registrations,0) AS registrations FROM v FULL JOIN r USING(country)
        ORDER BY views DESC,registrations DESC,country""",days=days)
    sections=await rows(db,f"""SELECT section,sum(views) AS views FROM lina_web.visits WHERE day>={since}
        GROUP BY section ORDER BY views DESC,section""",days=days)
    paths=await rows(db,f"""SELECT origin,destination,sum(moves) AS moves FROM lina_web.traffic_paths
        WHERE day>={since} GROUP BY origin,destination ORDER BY moves DESC,origin,destination LIMIT 12""",days=days)
    return {"metrics":metrics,"daily":daily,"countries":countries,"sections":sections,"paths":paths}
