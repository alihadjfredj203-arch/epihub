"""Install the local Windows OCR runtime matching the active Python architecture."""
import hashlib
import io
import struct
import urllib.request
import zipfile
from pathlib import Path

URL = "https://api.nuget.org/v3-flatcontainer/tesseract/5.2.0/tesseract.5.2.0.nupkg"
DIGEST = "202d82fc7c7d8384df7da57206d5e1f456ccdabd648c46e67cdfaa3a911d4795"


def install():
    destination = Path(__file__).resolve().parent / "instance"
    architecture = "x64" if struct.calcsize("P") == 8 else "x86"
    with urllib.request.urlopen(URL, timeout=60) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != DIGEST:
        raise RuntimeError("Unexpected OCR package checksum.")
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        for name in ("leptonica-1.82.0.dll", "tesseract50.dll"):
            package.extract(f"{architecture}/{name}", destination)
    print("Local Tesseract runtime installed.")


if __name__ == "__main__":
    install()
