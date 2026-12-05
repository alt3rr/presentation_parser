"""Parse public Speaker Deck presentations."""

import re
import ssl
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen


class DeckPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.deck_id = ""
        self.images = {}
        self.transcripts = {}
        self._text = None
        self._slide = None
        self._depth = 0

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()
        if tag == "meta" and attrs.get("property") == "og:title":
            self.title = attrs.get("content") or ""
        if "speakerdeck-embed" in classes and not self.deck_id:
            candidate = attrs.get("data-id") or ""
            if re.fullmatch(r"[a-f0-9]{32}", candidate):
                self.deck_id = candidate

        if tag == "div":
            if self._text is not None:
                self._depth += 1
            elif "slide-transcript" in classes:
                self._text = []
                self._depth = 1

        image = attrs.get("data-url") or ""
        index = slide_index(image)
        if index is not None:
            self.images[index] = image
        if tag == "a" and self._text is not None:
            self._slide = slide_index(attrs.get("href") or "")

    def handle_data(self, data):
        if self._text is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag != "div" or self._text is None:
            return
        self._depth -= 1
        if self._depth == 0:
            if self._slide is not None:
                self.transcripts[self._slide] = " ".join(" ".join(self._text).split())
            self._text = None
            self._slide = None


def slide_index(url):
    match = re.fullmatch(
        r"https://files\.speakerdeck\.com/presentations/[a-f0-9]{32}/slide_(\d+)\.[a-z]+(?:\?[^#]*)?",
        url,
    )
    return int(match[1]) if match else None


def fetch_page(url):
    try:
        with urlopen(url, timeout=20) as response:
            html = response.read().decode(response.headers.get_content_charset() or "utf-8")
    except HTTPError as error:
        if error.code == 404:
            raise OSError("Speaker Deck page was not found (HTTP 404).") from error
        raise OSError(f"Speaker Deck returned HTTP {error.code}: {error.reason}.") from error
    except URLError as error:
        raise OSError(connection_error_message(error.reason)) from error
    except TimeoutError as error:
        raise OSError(connection_error_message(error)) from error
    page = DeckPage()
    page.feed(html)
    page.close()
    return page


def connection_error_message(reason):
    if isinstance(reason, TimeoutError):
        return "Timed out while loading Speaker Deck."
    if isinstance(reason, ssl.SSLCertVerificationError):
        return f"Could not verify the TLS certificate for Speaker Deck. {reason}"
    return f"Could not connect to Speaker Deck. {reason}"


def parse(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc.lower() != "speakerdeck.com"
        or not re.fullmatch(r"/[\w-]+/[\w-]+/?", parsed.path)
    ):
        raise ValueError("Expected a public https://speakerdeck.com/author/deck URL.")

    page = fetch_page(url)
    if not page.title or not page.deck_id:
        raise ValueError("Speaker Deck presentation metadata is missing.")

    player = fetch_page(f"https://speakerdeck.com/player/{page.deck_id}")
    indexes = sorted(player.images)
    if not indexes or indexes != list(range(len(indexes))):
        raise ValueError("Speaker Deck did not return a contiguous slide list.")

    return {
        "source_url": url,
        "title": page.title,
        "slides": [
            {
                "order": index + 1,
                "content": page.transcripts.get(index, ""),
                "images": [player.images[index]],
            }
            for index in indexes
        ],
    }
