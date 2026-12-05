"""Select the presentation adapter for a public URL."""

from urllib.parse import urlsplit

from src.adapters import reveal, speakerdeck
from src.ocr import enrich


def parse_presentation(url):
    source = urlsplit(url)
    if source.scheme != "https" or not source.netloc:
        raise ValueError("Expected a public HTTPS presentation URL.")

    if source.netloc.lower() == "speakerdeck.com":
        return enrich(speakerdeck.parse(url))
    if reveal.matches(url):
        return enrich(reveal.parse(url))
    raise ValueError("Supported sources: Speaker Deck and Reveal.js on GitHub Pages or revealjs.com.")
