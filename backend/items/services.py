from io import BytesIO
from uuid import uuid4

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image, ImageOps


def store_item_image(upload):
    """Decode and re-encode an accepted image before placing it in MEDIA_ROOT."""
    upload.seek(0)
    with Image.open(upload) as source:
        source.load()
        image = ImageOps.exif_transpose(source)
        fmt = source.format
        if fmt == "JPEG":
            image = image.convert("RGB")
            extension = "jpg"
            mime = "JPEG"
            options = {"quality": 88, "optimize": True}
        elif fmt == "PNG":
            image = image.convert("RGBA")
            extension = "png"
            mime = "PNG"
            options = {"optimize": True}
        elif fmt == "WEBP":
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            extension = "webp"
            mime = "WEBP"
            options = {"quality": 88, "method": 6}
        else:
            raise ValueError("Unsupported image format")

    stream = BytesIO()
    image.save(stream, format=mime, **options)
    image_name = f"item_images/{uuid4().hex}.{extension}"
    return default_storage.save(image_name, ContentFile(stream.getvalue()))
