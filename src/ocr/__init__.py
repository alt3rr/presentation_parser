"""Read text from image-only slides using the installed Windows OCR engine."""

from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from src.http import fetch_bytes


MAX_SLIDES = 5
MAX_IMAGE_BYTES = 8 * 1024 * 1024
SCRIPT = Path(__file__).with_name("windows.ps1")


def supported_image(url, source_url):
    image = urlsplit(url)
    source = urlsplit(source_url)
    return image.scheme == "https" and (
        image.netloc.lower() == source.netloc.lower()
        or source.netloc.lower() == "speakerdeck.com"
        and image.netloc.lower() == "files.speakerdeck.com"
    )


def recognize(url, powershell, language):
    image, headers, _ = fetch_bytes(url, "Slide image", same_origin=True, max_bytes=MAX_IMAGE_BYTES)
    if headers.get_content_type() not in {"image/jpeg", "image/png", "image/bmp"}:
        raise OSError("Unsupported OCR image format.")

    with TemporaryDirectory() as directory:
        path = Path(directory) / "slide.img"
        path.write_bytes(image)
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), str(path), language],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=True,
        )
        return result.stdout.strip()


def enrich(deck):
    candidates = []
    for slide in deck["slides"]:
        if slide["content"].strip():
            continue
        url = next((image for image in slide["images"] if supported_image(image, deck["source_url"])), None)
        if url:
            candidates.append((slide, url))
    if not candidates:
        return deck

    powershell = shutil.which("powershell.exe") if sys.platform == "win32" else None
    summary = {"eligible": len(candidates), "attempted": 0, "recognized": 0, "failed": 0}
    deck["ocr"] = summary
    if not powershell:
        summary["unavailable"] = True
        return deck

    language = "ru" if re.search(r"[\u0400-\u04ff]", deck["title"]) else "en-US"
    for slide, url in candidates[:MAX_SLIDES]:
        summary["attempted"] += 1
        try:
            text = recognize(url, powershell, language)
        except (OSError, ValueError, subprocess.SubprocessError):
            summary["failed"] += 1
            continue
        if text:
            slide["content"] = text
            slide["text_source"] = "ocr"
            summary["recognized"] += 1
    return deck
