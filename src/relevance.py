"""Rank partially matching presentations by evidence in their title and slides."""

from collections import Counter

from src.keywords import topic_groups, topic_patterns
from src.translation import RUSSIAN


GENERAL_TERMS = {
    "history", "origin", "origins", "overview", "introduction", "basics", "effects",
    "presentation", "slides", "lecture",
    "история", "истории", "происхождение", "происхождения", "обзор", "введение",
    "основы", "влияние", "презентация", "слайды", "лекция",
}
MAX_TERM_DISTANCE = 120


def minimum_concepts(count):
    return (2 * count + 2) // 3


def topic_window(text, patterns):
    """Return the number of concepts and the first offset in the best text window."""
    positions = sorted(
        (hit.start(), index) for index, pattern in enumerate(patterns) for hit in pattern.finditer(text)
    )
    nearby = Counter()
    start = 0
    best = (0, 0)
    for offset, group in positions:
        nearby[group] += 1
        while offset - positions[start][0] > MAX_TERM_DISTANCE:
            old_group = positions[start][1]
            nearby[old_group] -= 1
            if not nearby[old_group]:
                del nearby[old_group]
            start += 1
        if len(nearby) > best[0]:
            best = len(nearby), positions[start][0]
            if best[0] == len(patterns):
                break
    return best


def relevance_patterns(variants):
    return [list(zip(topic_groups(topic), topic_patterns(topic))) for topic in variants]


def broader_queries(query):
    words = query.split()
    specific = [word for word in words if word.casefold() not in GENERAL_TERMS]
    if 2 <= len(specific) < len(words):
        return (" ".join(specific),)
    if len(words) == 3:
        return " ".join(words[::2]), " ".join(words[1:])
    if len(words) > 3:
        return " ".join(words[1:]), " ".join(words[:-1])
    if words:
        format_hint = "лекция" if RUSSIAN.search(query) else "lecture"
        if format_hint not in words:
            return (f"{query} {format_hint}",)
    return ()


def related_evidence(deck, alternatives):
    if deck.get("format") == "pdf" and not deck.get("presentation_like"):
        return None
    best = None
    title = deck.get("title", "")
    slides = [slide["content"] for slide in deck["slides"][:2]]
    for concepts in alternatives:
        specific = {index for index, (group, _) in enumerate(concepts) if group[0] not in GENERAL_TERMS}
        title_hits, *slide_hits = [
            {index for index, (_, pattern) in enumerate(concepts) if pattern.search(text)}
            for text in (title, *slides)
        ]
        for hits in (title_hits, *slide_hits):
            if len(hits) < 2 or not hits & specific:
                continue
            score = (
                len(hits) / len(concepts),
                len(hits & specific),
                len(title_hits & hits),
                sum(bool(slide & hits & specific) for slide in slide_hits),
            )
            terms = [group[0] for index, (group, _) in enumerate(concepts) if index in hits]
            if best is None or score > best[0]:
                best = score, terms
    return best
