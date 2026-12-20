from io import BytesIO

from flask import abort
from PIL import Image, ImageOps, UnidentifiedImageError


def prepare_image(upload, *, avatar=False):
    if not upload or not upload.filename:
        return None
    content = upload.read(4 * 1024 * 1024 + 1)
    if len(content) > 4 * 1024 * 1024:
        abort(400, "Choose an image no larger than 4 MB.")
    try:
        with Image.open(BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 20_000_000:
                abort(400, "Choose an image with fewer than 20 megapixels.")
            clean = ImageOps.exif_transpose(image).convert("RGB")
            if avatar:
                clean = ImageOps.fit(clean, (320, 320), method=Image.Resampling.LANCZOS)
            else:
                clean.thumbnail((1200, 1200))
            output = BytesIO()
            clean.save(output, format="JPEG", quality=84)
            return output.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        abort(400, "Choose a valid JPEG, PNG, or WebP image.")
