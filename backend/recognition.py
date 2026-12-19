"""Local OCR of bounded cells. Native PDF text uses the same cell coordinates."""
import ctypes as ct
import io
import os
from pathlib import Path
from ctypes.util import find_library

import numpy as np
import pypdfium2 as pdf
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent
MAX_PIXELS = 12_000_000


class Reader:
    def __init__(self):
        architecture = "x64" if ct.sizeof(ct.c_void_p) == 8 else "x86"
        library = ROOT.parent / "instance" / architecture / "tesseract50.dll"
        self.api = ct.CDLL(str(library) if os.name == "nt" else find_library("tesseract") or "libtesseract.so")
        ptr, integer = ct.c_void_p, ct.c_int
        for name, result, arguments in [
            ("TessBaseAPICreate", ptr, []),
            ("TessBaseAPIInit3", integer, [ptr, ct.c_char_p, ct.c_char_p]),
            ("TessBaseAPISetPageSegMode", None, [ptr, integer]),
            ("TessBaseAPISetImage", None, [ptr, ct.c_char_p, integer, integer, integer, integer]),
            ("TessBaseAPIGetUTF8Text", ptr, [ptr]),
            ("TessDeleteText", None, [ptr]),
            ("TessBaseAPIDelete", None, [ptr]),
        ]:
            function = getattr(self.api, name)
            function.restype = result
            function.argtypes = arguments
        self.handle = self.api.TessBaseAPICreate()
        if self.api.TessBaseAPIInit3(self.handle, os.fsencode(ROOT), b"fra"):
            self.close()
            raise RuntimeError("French OCR unavailable")
        self.api.TessBaseAPISetPageSegMode(self.handle, 6)
        self.cache = {}

    def close(self):
        self.api.TessBaseAPIDelete(self.handle)

    def read(self, pixels):
        if not pixels.size:
            return ""
        # Distance from the cell background also recovers low-contrast coloured labels.
        background = np.median(pixels.reshape(-1, 3), axis=0).astype(np.int16)
        ink = np.abs(pixels.astype(np.int16) - background).max(axis=2)
        mask = ink > 45
        ys, xs = np.where(mask)
        if len(xs) < 10 or np.ptp(xs) < 3:
            return ""
        ink = ink[ys.min():ys.max()+1, xs.min():xs.max()+1]
        key = (ink.shape, ink.tobytes())
        if key in self.cache:
            return self.cache[key]
        if len(self.cache) > 450:
            raise ValueError("Too many cells")
        gray = Image.fromarray((255 - ink.astype(np.int32) * 255 // max(55, int(ink.max()))).astype("uint8"))
        scale = max(1, min(5, 48 / gray.height, 2100 / gray.width))
        image = ImageOps.expand(gray.resize((round(gray.width * scale), round(gray.height * scale)), Image.Resampling.LANCZOS), 12, 255)
        raw = image.tobytes()
        self.api.TessBaseAPISetImage(self.handle, raw, image.width, image.height, 1, image.width)
        pointer = self.api.TessBaseAPIGetUTF8Text(self.handle)
        if not pointer:
            return ""
        text = ct.string_at(pointer).decode().strip()
        self.api.TessDeleteText(pointer)
        self.cache[key] = text
        return text


def lines(mask, axis, ratio, gap=1):
    indices = np.flatnonzero(mask.mean(axis=axis) >= ratio)
    return [int(round(group.mean())) for group in np.split(indices, np.where(np.diff(indices) > gap)[0]+1) if group.size]


class Grid:
    def __init__(self, image, reader, text=None, scale=1, compressed=False):
        self.compressed = compressed
        self.rgb = np.asarray(image.convert("RGB"))
        self.dark = np.asarray(image.convert("L")) < 192
        self.reader = reader
        self.text = text
        self.scale = scale
        self.height, self.width = self.dark.shape
        self.pad = max(1, round(self.width / 1000))
        self.gap = max(2, round(self.width / 260))

    def read(self, left, top, right, bottom):
        if right <= left or bottom <= top:
            return ""
        if self.text:
            content = self.text.get_text_bounded(left / self.scale, (self.height-bottom) / self.scale,
                                                 right / self.scale, (self.height-top) / self.scale)
            if content.strip():
                return content.strip()
        if self.reader is None:
            return ""
        return self.reader.read(self.rgb[top:bottom, left:right])


def extract(content, extension, kind):
    from .timetables import assign_exam_offsets, parse, times
    reader = None
    try:
        if extension != "pdf":
            with Image.open(io.BytesIO(content), formats=["PNG" if extension == "png" else "JPEG"]) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise ValueError("Image too large")
                image = ImageOps.exif_transpose(image)
                image.thumbnail((2200, 3200))
                reader = Reader()
                result = parse(Grid(image, reader, compressed=extension != "png"), kind)
                if kind == "Exam":
                    assign_exam_offsets(result)
                return result
        if not content.startswith(b"%PDF-"):
            raise ValueError("Invalid PDF")
        result = []
        with pdf.PdfDocument(content) as document:
            if not 1 <= len(document) <= 6:
                raise ValueError("Page limit")
            for page in document:
                width, height = page.get_size()
                scale = min(1800 / width, 2800 / height, 4)
                text = page.get_textpage()
                compressed = False
                images = list(page.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_IMAGE]))
                chars = text.count_chars()
                if not chars and len(images) == 1:
                    compressed = "DCTDecode" in images[0].get_filters()
                    native_width, native_height = images[0].get_px_size()
                    if native_width <= 2200 and native_height <= 3200 and abs(native_width/width-native_height/height) < .01:
                        scale = native_width / width
                bitmap = page.render(scale=scale)
                # Empty cells on a text timetable need no OCR. Keep the OCR
                # fallback for scans and mixed pages with rasterized content.
                native = not images and chars > 0 and len(times(text.get_text_range(0, min(chars, 4096)))) >= 2
                if not native and reader is None:
                    reader = Reader()
                result.extend(parse(Grid(bitmap.to_pil(), None if native else reader, text, scale, compressed), kind))
                text.close()
                bitmap.close()
                page.close()
        if kind == "Exam":
            assign_exam_offsets(result)
        return result
    finally:
        if reader is not None:
            reader.close()


if __name__ == "__main__":
    import json
    import sys

    try:
        rows = extract(sys.stdin.buffer.read(), sys.argv[1], sys.argv[2])
    except (OSError, RuntimeError) as exc:
        sys.exit(2 if isinstance(exc, (FileNotFoundError, RuntimeError)) else 1)
    print(json.dumps(rows))
