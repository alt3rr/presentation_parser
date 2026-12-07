"""Look up presentation pages by topic in a publisher's public sitemap."""

from datetime import date
from functools import lru_cache
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from src.adapters import theslide
from src.keywords import LECTURE_WORDS, topic_groups, wants_lecture
from src.public_web import fetch_public


SITEMAP = "https://theslide.ru/sitemap.xml"
MAX_SITEMAPS = 8
MAX_SITEMAP_BYTES = 5 * 1024 * 1024
CYRILLIC = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
LATIN = ("a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p",
         "r", "s", "t", "u", "f", "h", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya")
TRANSLITERATION = str.maketrans(dict(zip(CYRILLIC, LATIN)))


def slug_words(text):
    return tuple(re.findall(r"[a-z0-9]+", text.casefold().translate(TRANSLITERATION)))


@lru_cache(maxsize=MAX_SITEMAPS + 1)
def sitemap_entries(url, day):
    data, _, _ = fetch_public(url, same_origin=True, max_bytes=MAX_SITEMAP_BYTES)
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise ValueError("TheSlide вернул некорректную карту сайта.") from error
    children = root.findall("{*}sitemap/{*}loc")
    if children:
        return tuple(node.text.strip() for node in children if node.text and is_child_sitemap(node.text.strip()))
    return tuple(
        (node.text.strip(), slug_words(unquote(urlsplit(node.text.strip()).path.rstrip("/").rsplit("/", 1)[-1])))
        for node in root.findall("{*}url/{*}loc") if node.text and theslide.matches(node.text.strip())
    )


def is_child_sitemap(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc == theslide.HOST and parts.path == "/sitemap.xml"


def theslide_candidates(query):
    concepts = [tuple(slug_words(alias) for alias in group) for group in topic_groups(query)]
    if not concepts:
        return
    threshold = (2 * len(concepts) + 2) // 3
    lecture_labels = {word for label in LECTURE_WORDS for word in slug_words(label)} if wants_lecture(query) else set()
    day = date.today()
    for sitemap in sitemap_entries(SITEMAP, day)[:MAX_SITEMAPS]:
        ranked = []
        for url, words in sitemap_entries(sitemap, day):
            word_set = set(words)
            if lecture_labels and not word_set.intersection(lecture_labels):
                continue
            count = sum(any(alias and all(word in word_set for word in alias) for alias in group) for group in concepts)
            if count >= threshold:
                ranked.append((-count, len(words), url))
        for _, _, url in sorted(ranked):
            yield url
