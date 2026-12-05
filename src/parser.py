"""Select the presentation adapter for a public URL."""

from urllib.parse import urlsplit

from src.adapters import speakerdeck


ADAPTERS = {"speakerdeck.com": speakerdeck}


def parse_presentation(url):
    source = urlsplit(url)
    if source.scheme != "https" or not source.netloc:
        raise ValueError("Expected a public HTTPS presentation URL.")

    adapter = ADAPTERS.get(source.netloc.lower())
    if adapter is None:
        supported = ", ".join(sorted(ADAPTERS))
        raise ValueError(f"Unsupported presentation source. Supported hosts: {supported}.")

    return adapter.parse(url)
