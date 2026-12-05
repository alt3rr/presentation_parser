"""Select the presentation adapter for a public URL."""

from urllib.parse import urlsplit

from src.adapters import pptx, reveal, speakerdeck
from src.ocr import enrich
from src.public_web import fetch_public


PPTX_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def parse_presentation(url):
    source = urlsplit(url)
    if source.scheme != "https" or not source.netloc:
        raise ValueError("Expected a public HTTPS presentation URL.")

    if source.netloc.lower() == "speakerdeck.com":
        return enrich(speakerdeck.parse(url))
    if reveal.matches(url):
        return enrich(reveal.parse(url))
    if source.netloc.lower() == "github.com" and source.path.lower().endswith(".pptx") and "/blob/" in source.path:
        url = "https://raw.githubusercontent.com" + source.path.replace("/blob/", "/", 1)
    body, headers, final_url = fetch_public(url)
    if body.startswith(b"PK\x03\x04") or headers.get_content_type() == PPTX_TYPE:
        return pptx.parse_bytes(body, final_url)
    if headers.get_content_type() in {"text/html", "application/xhtml+xml"}:
        html = body.decode(headers.get_content_charset() or "utf-8", errors="replace")
        deck = reveal.parse_html(final_url, final_url, html)
        if deck is not None:
            host = urlsplit(final_url).netloc.lower()
            for slide in deck["slides"]:
                slide["images"] = [image for image in slide["images"]
                                   if urlsplit(image).scheme == "https"
                                   and urlsplit(image).netloc.lower() == host]
            return enrich(deck)
    raise ValueError("No supported presentation structure was found at this URL.")
