"""Extract text from PDF pages and classify likely slide decks."""

from io import BytesIO
import json
from pathlib import PurePosixPath
import re
from statistics import median
import subprocess
import sys
from urllib.parse import unquote, urldefrag, urlsplit

from src.runtime import PROJECT, project_python


MAX_PAGES = 300
MAX_TEXT = 4 * 1024 * 1024
SLIDE_HINT = re.compile(r"\b(slides?|presentation|beamer|powerpoint|слайды|презентация)\b", re.IGNORECASE)


def parse_bytes(data, url, *, local_only=False):
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as error:
        python = None if local_only else project_python()
        if python is None:
            raise ValueError("Для разбора PDF установи зависимости из requirements.txt.") from error
        try:
            process = subprocess.run(
                [str(python), "-m", "src.adapters.pdf", url],
                cwd=PROJECT, input=data, capture_output=True, timeout=30, check=True,
            )
            response = json.loads(process.stdout)
        except subprocess.TimeoutExpired as failure:
            raise ValueError("Разбор PDF превысил лимит времени.") from failure
        except (OSError, ValueError, subprocess.SubprocessError) as failure:
            raise ValueError("Не удалось запустить локальный PDF-парсер из .venv.") from failure
        if "error" in response:
            raise ValueError(response["error"])
        return response["presentation"]

    url = urldefrag(url).url
    filename = PurePosixPath(unquote(urlsplit(url).path)).stem
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("PDF защищён паролем.")
        count = len(reader.pages)
        if not 0 < count <= MAX_PAGES:
            raise ValueError("PDF содержит неподдерживаемое число страниц.")

        slides = []
        landscape = 0
        text_size = 0
        word_counts = []
        for order, page in enumerate(reader.pages, start=1):
            width, height = float(page.mediabox.width), float(page.mediabox.height)
            if page.rotation % 180:
                width, height = height, width
            landscape += width > height * 1.15
            text = (page.extract_text() or "").strip()
            text_size += len(text)
            if text_size > MAX_TEXT:
                raise ValueError("Извлечённый текст PDF превышает допустимый объём.")
            word_counts.append(len(text.split()))
            slides.append({
                "order": order,
                "content": text,
                "images": [],
                "page_url": f"{url}#page={order}",
            })
        metadata = reader.metadata
        title = (metadata.title or "").strip() if metadata else ""
        compact = median(word_counts) <= 250
        presentation_like = count > 1 and compact and (
            landscape >= count * 0.75
            or SLIDE_HINT.search(f"{title} {filename.replace('_', ' ').replace('-', ' ')}") is not None
            or reader.page_mode == "/FullScreen"
        )
    except (PdfReadError, KeyError, TypeError, RecursionError, NotImplementedError) as error:
        raise ValueError("Не удалось прочитать структуру PDF.") from error

    return {
        "source_url": url,
        "title": title or filename or "PDF",
        "format": "pdf",
        "presentation_like": presentation_like,
        "slides": slides,
    }


if __name__ == "__main__":
    try:
        result = {"presentation": parse_bytes(sys.stdin.buffer.read(), sys.argv[1], local_only=True)}
    except ValueError as error:
        result = {"error": str(error)}
    print(json.dumps(result))
