import asyncio
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, UnidentifiedImageError

from .core import Problem, require, row, rows, run


def stamp(image,order_id):
    text=f"Lina Calof  /  LC-{order_id}"
    size=max(8,min(64,round(min(image.size)*.024)))
    font=ImageFont.load_default(size=size)
    box=font.getbbox(text,stroke_width=1)
    label=Image.new("RGBA",(box[2]-box[0]+4,box[3]-box[1]+4))
    draw=ImageDraw.Draw(label)
    draw.text((2-box[0],2-box[1]),text,font=font,fill=(255,251,247,122),
              stroke_width=1,stroke_fill=(33,15,25,104))
    for x,y in ((.12,.16),(.68,.49),(.29,.85)):
        position=(round(max(0,image.width-label.width)*x),round(max(0,image.height-label.height)*y))
        image.paste(label,position,label)


def render_photo(data,mime,kind,order_id=None):
    try:
        with Image.open(BytesIO(data),formats=("JPEG","PNG","WEBP")) as photo:
            if kind=="full" and getattr(photo,"is_animated",False):
                # Preserve moving photos and their timing. The viewer also labels each purchased piece.
                return data,mime
            if kind in ("blur","thumb"):
                edge=80 if kind=="blur" else 540
                photo.draft("RGB",(edge,edge))
                photo.thumbnail((edge,edge),Image.Resampling.LANCZOS)
            ImageOps.exif_transpose(photo,in_place=True)
            alpha="A" in photo.getbands() or "transparency" in photo.info
            image=photo.convert("RGBA" if alpha else "RGB")
            image.info.clear()
            output=BytesIO()
            if kind=="blur":
                image=image.filter(ImageFilter.GaussianBlur(max(2,min(image.size)*.065)))
                image.save(output,"WEBP",quality=72,method=3)
                return output.getvalue(),"image/webp"
            stamp(image,order_id)
            if alpha:
                image.save(output,"PNG")
                return output.getvalue(),"image/png"
            image.save(output,"JPEG",quality=93,subsampling=0)
            return output.getvalue(),"image/jpeg"
    except (UnidentifiedImageError,Image.DecompressionBombError,OSError,ValueError) as exc:
        raise Problem(415,"No se pudo procesar la fotografía. Comprueba que sea una imagen JPG, PNG o WebP válida.") from exc


async def bitmap(db,studio,mid,kind,order_id=None):
    item=await row(db,"SELECT mime,blurred_preview FROM lina_web.media WHERE id=:mid",mid=mid)
    require(item and item["mime"].startswith("image/"),"Vista no disponible.",404)
    if kind=="blur" and item["blurred_preview"] is not None:
        return item["blurred_preview"],"image/webp"
    async with studio.image_slots:
        chunks=await rows(db,"SELECT data FROM lina_web.chunks WHERE media=:mid ORDER BY part",mid=mid)
        data=b"".join(chunk["data"] for chunk in chunks)
        rendered,mime=await asyncio.to_thread(render_photo,data,item["mime"],kind,order_id)
        if kind=="blur":
            await run(db,"UPDATE lina_web.media SET blurred_preview=:preview WHERE id=:mid AND blurred_preview IS NULL",
                      preview=rendered,mid=mid)
        return rendered,mime
