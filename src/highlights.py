"""Build a short, source-linked reading list from matching slide excerpts."""

from itertools import zip_longest

from src.keywords import topic_terms


MAX_HIGHLIGHTS = 5
MIN_WORDS = 6


def slide_highlights(results):
    groups = []
    for result in results:
        deck = result.get("presentation")
        if deck is None:
            continue
        slides = {slide["order"]: slide for slide in deck["slides"]}
        heading = deck.get("title") or result["title"]
        title = set(topic_terms(heading))
        candidates = []
        for match in result.get("matches", ()):
            excerpt = match["excerpt"]
            words = set(topic_terms(excerpt))
            if len(words) < MIN_WORDS or words <= title:
                continue
            order = match["order"]
            slide = slides[order]
            candidates.append((words, {
                "url": result["url"],
                "source_url": slide.get("page_url") or deck.get("source_url") or result["url"],
                "title": heading,
                "order": order,
                "excerpt": excerpt,
            }))
        groups.append(candidates)

    selected = []
    selected_words = []
    for rank in zip_longest(*groups):
        for candidate in rank:
            if candidate is None:
                continue
            words, excerpt = candidate
            if any(len(words & previous) * 4 >= len(words | previous) * 3 for previous in selected_words):
                continue
            selected_words.append(words)
            selected.append(excerpt)
            if len(selected) == MAX_HIGHLIGHTS:
                return selected
    return selected
