"""Extract text from PDF pages and classify likely slide decks."""

from io import BytesIO
from pathlib import PurePosixPath
import re
from statistics import median
from urllib.parse import unquote, urldefrag, urlsplit


MAX_PAGES = 300
MAX_TEXT = 4 * 1024 * 1024
SLIDE_HINT = re.compile(r"\b(slides?|presentation|beamer|powerpoint|слайды|презентация)\b", re.IGNORECASE)


def parse_bytes(data, url):
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as error:
        raise ValueError("Для разбора PDF установи зависимости из requirements.txt.") from error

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
