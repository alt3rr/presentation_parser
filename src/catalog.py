"""Build and query the local presentation index."""

from contextlib import closing
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlencode, urljoin, urlsplit

from src.adapters import speakerdeck
from src.http import fetch_text
from src.parser import parse_presentation


DATABASE = Path("presentation-index.sqlite3")
CATALOG = "https://speakerdeck.com/c/programming"
STOP_WORDS = {"что", "такое", "это", "про", "о", "об", "the", "what", "is", "about"}
OOP_WORDS = {"ооп", "oop"}
MAX_CATALOG_PAGES = 4
EXTRA_DOWNLOAD_ATTEMPTS = 5


class CatalogPage(HTMLParser):
    def __init__(self, base_url):
        super().__init__()
        self.base_url = base_url
        self.urls = {}
        self.next_url = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag != "a":
            return
        url = urljoin(self.base_url, attrs.get("href") or "")
        if "deck-preview-link" in (attrs.get("class") or "").split():
            if speakerdeck.matches(url):
                self.urls[url.rstrip("/")] = None
        elif "next" in (attrs.get("rel") or "").split():
            source, destination = urlsplit(self.base_url), urlsplit(url)
            if (source.scheme, source.netloc, source.path) == (
                destination.scheme, destination.netloc, destination.path
            ) and destination.query:
                self.next_url = destination._replace(fragment="").geturl()


def open_index():
    database = sqlite3.connect(DATABASE)
    try:
        database.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS decks
            USING fts5(url UNINDEXED, title, content, tokenize='unicode61')
        """)
        database.execute("""
            CREATE TABLE IF NOT EXISTS presentations (
                url TEXT PRIMARY KEY, payload TEXT NOT NULL
            )
        """)
    except sqlite3.Error:
        database.close()
        raise
    return database


def topic_terms(topic):
    words = re.findall(r"[^\W_]+", topic.casefold())
    return list(dict.fromkeys(word for word in words if word not in STOP_WORDS))


def save_deck(database, url, deck):
    content = "\n".join(slide["content"] for slide in deck["slides"])
    with database:
        database.execute("DELETE FROM decks WHERE url = ?", (url,))
        database.execute(
            "INSERT INTO decks(url, title, content) VALUES (?, ?, ?)",
            (url, deck["title"], content),
        )
        database.execute(
            "INSERT OR REPLACE INTO presentations(url, payload) VALUES (?, ?)",
            (url, json.dumps(deck, ensure_ascii=False)),
        )


def index_url(url):
    deck = parse_presentation(url)
    index_presentation(deck)
    return {"indexed": 1, "errors": []}


def index_presentation(deck):
    with closing(open_index()) as database:
        save_deck(database, deck["source_url"], deck)


def catalog_page(offset, limit=20):
    if not DATABASE.is_file():
        return {"total": 0, "items": []}
    with closing(open_index()) as database:
        rows = database.execute("""
            SELECT d.title, d.url, p.url IS NOT NULL AS cached
            FROM decks AS d LEFT JOIN presentations AS p ON d.url = p.url
            ORDER BY d.rowid DESC LIMIT ? OFFSET ?
        """, (limit, offset))
        items = [{"title": title, "url": url, "cached": bool(cached)} for title, url, cached in rows]
        total, = database.execute("SELECT COUNT(*) FROM decks").fetchone()
    return {"total": total, "items": items}


def index_catalog(limit, topic=None, *, exclude=(), skip_cached=False):
    if not 1 <= limit <= 20:
        raise ValueError("Число презентаций должно быть от 1 до 20.")
    page_url = CATALOG
    if topic is not None:
        terms = topic_terms(topic)
        if not terms:
            raise ValueError("Укажи тему для поиска.")
        query = " ".join(
            "object-oriented programming" if term in OOP_WORDS else term for term in terms
        )
        page_url = urljoin(CATALOG, "/search?" + urlencode({"q": query}))

    discovered = []
    errors = []
    seen_urls = set(exclude)
    seen_pages = set()
    warning = None
    with closing(open_index()) as database:
        while page_url and page_url not in seen_pages and len(seen_pages) < MAX_CATALOG_PAGES:
            seen_pages.add(page_url)
            page = CatalogPage(page_url)
            try:
                page.feed(fetch_text(page_url, "Speaker Deck"))
            except OSError as error:
                if len(seen_pages) == 1:
                    raise
                warning = str(error)
                break
            page.close()
            if len(seen_pages) == 1 and not page.urls and not page.next_url and topic is None:
                raise ValueError("В каталоге Speaker Deck не найдены ссылки на презентации.")
            for url in page.urls:
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                if skip_cached and database.execute(
                    "SELECT 1 FROM presentations WHERE url = ?", (url,)
                ).fetchone():
                    continue
                try:
                    deck = parse_presentation(url)
                except (OSError, ValueError) as error:
                    errors.append({"url": url, "error": str(error)})
                else:
                    save_deck(database, url, deck)
                    discovered.append({"title": deck["title"], "url": url, "presentation": deck})

                if len(discovered) == limit or len(discovered) + len(errors) >= limit + EXTRA_DOWNLOAD_ATTEMPTS:
                    return {"indexed": len(discovered), "errors": errors, "discovered": discovered}
            page_url = page.next_url
    report = {"indexed": len(discovered), "errors": errors, "discovered": discovered}
    if warning:
        report["warning"] = warning
    return report


def search_index(topic, limit):
    words = topic_terms(topic)
    if not words:
        raise ValueError("Укажи тему для поиска.")
    if not 1 <= limit <= 20:
        raise ValueError("Число результатов должно быть от 1 до 20.")
    if not DATABASE.is_file():
        raise ValueError("Каталог пуст. Сначала выполни python -m src.main index.")
    groups = [f'"{word}"' for word in words]
    oop_phrase = {"object", "oriented", "programming"}
    if OOP_WORDS.intersection(words) or oop_phrase <= set(words):
        aliases = OOP_WORDS | (oop_phrase if oop_phrase <= set(words) else set())
        groups = [f'"{word}"' for word in words if word not in aliases]
        groups.append('("ооп" OR "oop" OR "object oriented programming")')
    with closing(open_index()) as database:
        rows = database.execute(
            """
            WITH complete_matches AS (SELECT rowid FROM decks WHERE decks MATCH ?)
            SELECT title, url FROM decks
            WHERE decks MATCH ?
            ORDER BY decks.rowid NOT IN (SELECT rowid FROM complete_matches),
                     bm25(decks, 0, 5, 1), url
            LIMIT ?
            """,
            (" AND ".join(groups), " OR ".join(groups), limit),
        )
        return [{"title": title, "url": url} for title, url in rows]


def cached_presentation(url):
    if not DATABASE.is_file():
        return None
    with closing(open_index()) as database:
        row = database.execute("SELECT payload FROM presentations WHERE url = ?", (url,)).fetchone()
    return json.loads(row[0]) if row else None
