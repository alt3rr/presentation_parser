"""Build and query the local presentation index."""

from contextlib import closing
from html.parser import HTMLParser
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlencode, urljoin, urlsplit

from src.adapters import speakerdeck
from src.http import fetch_text
from src.keywords import OOP_WORDS, topic_groups, topic_patterns, topic_terms, topic_variants, wants_lecture
from src.parser import parse_presentation
from src.reveal_catalog import discover_site
from src.web_discovery import document_matches, is_lecture, web_presentations
from src.query_planning import alternate_formulations


DATABASE = Path("presentation-index.sqlite3")
CATALOG = "https://speakerdeck.com/c/programming"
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


def index_site(seed, limit):
    with closing(open_index()) as database:
        def is_cached(url):
            return database.execute("SELECT 1 FROM presentations WHERE url = ?", (url,)).fetchone() is not None

        decks, errors = discover_site(seed, limit, is_cached)
        for deck in decks:
            save_deck(database, deck["source_url"], deck)
    return {"indexed": len(decks), "errors": errors}


def index_web(topic, limit, *, exclude=(), log=None, on_partial=None):
    words = topic_terms(topic)
    if not words:
        raise ValueError("Укажи тему для поиска.")
    if not 1 <= limit <= 20:
        raise ValueError("Число презентаций должно быть от 1 до 20.")
    variants = topic_variants(topic)
    query = web_query(variants[-1], concise=True)
    localized_query = " ".join(words) if len(variants) > 1 else None
    options = {"log": log} if log is not None else {}
    if on_partial is not None:
        options["on_partial"] = on_partial
        if alternate_queries := tuple(dict.fromkeys(
            query for variant in variants for query in alternate_formulations(variant)
        )):
            options["alternate_queries"] = alternate_queries
    decks = web_presentations(query, limit, exclude=exclude, localized_query=localized_query, **options)
    with closing(open_index()) as database:
        for deck in decks:
            save_deck(database, deck["source_url"], deck)
    return [
        {"title": deck["title"], "url": deck["source_url"], "presentation": deck}
        for deck in decks
    ]


def web_query(topic, *, concise=False):
    words = topic_terms(topic)
    if concise:
        framing = {"origin", "origins", "overview", "introduction", "explanation"}
        core = [word for word in words if word not in framing]
        if len(core) >= 2:
            words = core
    return " ".join(
        "object-oriented programming" if word in OOP_WORDS else word for word in words
    )


def saved_urls():
    if not DATABASE.is_file():
        return set()
    with closing(open_index()) as database:
        return {url for url, in database.execute("SELECT url FROM presentations")}


def index_topics(topics, limit, *, progress=None):
    cleaned = list(dict.fromkeys(topic.strip() for topic in topics if topic.strip()))
    if not 1 <= len(cleaned) <= 8 or any(len(topic) > 250 or not topic_terms(topic) for topic in cleaned):
        raise ValueError("Укажи от одной до восьми тем длиной до 250 символов.")
    if not 1 <= limit <= 20:
        raise ValueError("Число презентаций должно быть от 1 до 20.")
    report = {"indexed": 0, "errors": [], "topics": []}
    for position, topic in enumerate(cleaned, start=1):
        if progress is not None:
            progress(f"collecting:{position}/{len(cleaned)}")
        found = 0
        errors = []
        try:
            found = len(index_web(topic, limit, exclude=saved_urls()))
        except OSError as error:
            errors.append({"error": str(error)})
        if found < limit:
            try:
                extra = index_catalog(limit - found, topic, skip_cached=True)
            except OSError as error:
                errors.append({"error": str(error)})
            else:
                found += extra["indexed"]
                errors.extend(extra["errors"])
                if extra.get("warning"):
                    errors.append({"error": extra["warning"]})
        report["indexed"] += found
        report["topics"].append({"topic": topic, "indexed": found})
        report["errors"].extend({"topic": topic, **error} for error in errors)
    return report


def catalog_page(offset, limit=20, topic=""):
    if not DATABASE.is_file():
        return {"total": 0, "items": []}
    with closing(open_index()) as database:
        database.execute("BEGIN")
        if topic:
            complete, partial = search_queries(topic)
            rows = database.execute("""
                WITH complete_matches AS (SELECT rowid FROM decks WHERE decks MATCH ?)
                SELECT decks.title, decks.url, p.url IS NOT NULL,
                       snippet(decks, 2, '', '', ' … ', 16),
                       decks.rowid IN (SELECT rowid FROM complete_matches)
                FROM decks LEFT JOIN presentations AS p ON decks.url = p.url
                WHERE decks MATCH ?
                ORDER BY decks.rowid NOT IN (SELECT rowid FROM complete_matches),
                         bm25(decks, 0, 5, 1), decks.url
                LIMIT ? OFFSET ?
            """, (complete, partial, limit, offset))
            items = [
                {"title": title, "url": url, "cached": bool(cached), "excerpt": excerpt,
                 "partial": not complete}
                for title, url, cached, excerpt, complete in rows
            ]
            total, = database.execute("SELECT COUNT(*) FROM decks WHERE decks MATCH ?", (partial,)).fetchone()
        else:
            rows = database.execute("""
                SELECT d.title, d.url, p.url IS NOT NULL AS cached
                FROM decks AS d LEFT JOIN presentations AS p ON d.url = p.url
                ORDER BY d.rowid DESC LIMIT ? OFFSET ?
            """, (limit, offset))
            items = [{"title": title, "url": url, "cached": bool(cached)} for title, url, cached in rows]
            total, = database.execute("SELECT COUNT(*) FROM decks").fetchone()
    result = {"total": total, "items": items}
    if topic:
        variants = topic_variants(topic)
        if len(variants) > 1:
            result["query_translation"] = variants[-1]
    return result


def index_catalog(limit, topic=None, *, exclude=(), skip_cached=False, on_partial=None):
    if not 1 <= limit <= 20:
        raise ValueError("Число презентаций должно быть от 1 до 20.")
    page_url = CATALOG
    if topic is not None:
        terms = topic_terms(topic)
        if not terms:
            raise ValueError("Укажи тему для поиска.")
        query = web_query(topic)
        page_url = urljoin(CATALOG, "/search?" + urlencode({"q": query}))

    discovered = []
    errors = []
    patterns = [topic_patterns(variant) for variant in topic_variants(topic)] if topic is not None else []
    lecture = topic is not None and wants_lecture(topic)
    downloads = 0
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
                downloads += 1
                try:
                    deck = parse_presentation(url)
                except (OSError, ValueError) as error:
                    errors.append({"url": url, "error": str(error)})
                else:
                    if lecture and not is_lecture(deck):
                        continue
                    if topic is None or any(document_matches(deck, variant, opening_only=lecture) for variant in patterns):
                        save_deck(database, url, deck)
                        discovered.append({"title": deck["title"], "url": url, "presentation": deck})
                    elif on_partial is not None:
                        on_partial(deck)

                if len(discovered) == limit or downloads >= limit + EXTRA_DOWNLOAD_ATTEMPTS:
                    return {"indexed": len(discovered), "errors": errors, "discovered": discovered}
            page_url = page.next_url
    report = {"indexed": len(discovered), "errors": errors, "discovered": discovered}
    if warning:
        report["warning"] = warning
    return report


def search_queries(topic):
    alternatives = [topic_groups(variant) for variant in topic_variants(topic)]
    groups = [
        ["(" + " OR ".join(f'"{term}"' for term in group) + ")" for group in concepts]
        for concepts in alternatives if concepts
    ]
    if not groups:
        raise ValueError("Укажи тему для поиска.")
    complete = " OR ".join("(" + " AND ".join(variant) + ")" for variant in groups)
    partial = " OR ".join(group for variant in groups for group in variant)
    return complete, partial


def search_index(topic, limit):
    if not topic_terms(topic):
        raise ValueError("Укажи тему для поиска.")
    if not 1 <= limit <= 20:
        raise ValueError("Число результатов должно быть от 1 до 20.")
    if not DATABASE.is_file():
        raise ValueError("Каталог пуст. Сначала выполни python -m src.main index.")
    return [
        {"title": item["title"], "url": item["url"]}
        for item in catalog_page(0, limit, topic.strip())["items"]
    ]


def cached_presentation(url):
    if not DATABASE.is_file():
        return None
    with closing(open_index()) as database:
        row = database.execute("SELECT payload FROM presentations WHERE url = ?", (url,)).fetchone()
    return json.loads(row[0]) if row else None
