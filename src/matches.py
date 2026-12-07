"""Find slides that explain a topic match and provide short excerpts."""

from src.keywords import topic_patterns, topic_variants
from src.relevance import minimum_concepts, topic_window

MAX_MATCHES = 3
EXCERPT_LENGTH = 180


def matching_slides(topic, presentation, *, variants=None):
    variants = topic_variants(topic) if variants is None else variants
    alternatives = [patterns for variant in variants if (patterns := topic_patterns(variant))]
    if not alternatives:
        return []

    matches = []
    for slide in presentation["slides"]:
        text = " ".join(slide["content"].split())
        windows = []
        for patterns in alternatives:
            count, offset = topic_window(text, patterns)
            if count >= minimum_concepts(len(patterns)):
                windows.append((count / len(patterns), count, -offset))
        if not windows:
            continue
        coverage, count, offset = max(windows)
        first = -offset
        start = max(0, first - EXCERPT_LENGTH // 3)
        end = min(len(text), start + EXCERPT_LENGTH)
        excerpt = text[start:end].strip()
        if start:
            excerpt = "…" + excerpt
        if end < len(text):
            excerpt += "…"
        matches.append(((coverage, count), {"order": slide["order"], "excerpt": excerpt}))

    matches.sort(key=lambda hit: (-hit[0][0], -hit[0][1], hit[1]["order"]))
    best = matches[0][0] if matches else None
    return [match for score, match in matches[:MAX_MATCHES] if score == best]
