"""Find slides that explain a topic match and provide short excerpts."""

from src.keywords import topic_patterns

MAX_MATCHES = 3
EXCERPT_LENGTH = 180


def matching_slides(topic, presentation):
    patterns = topic_patterns(topic)
    if not patterns:
        return []

    matches = []
    for slide in presentation["slides"]:
        text = " ".join(slide["content"].split())
        hits = [match for pattern in patterns if (match := pattern.search(text))]
        if not hits:
            continue
        first = min(match.start() for match in hits)
        start = max(0, first - EXCERPT_LENGTH // 3)
        end = min(len(text), start + EXCERPT_LENGTH)
        excerpt = text[start:end].strip()
        if start:
            excerpt = "…" + excerpt
        if end < len(text):
            excerpt += "…"
        matches.append((len(hits), {"order": slide["order"], "excerpt": excerpt}))

    matches.sort(key=lambda hit: (-hit[0], hit[1]["order"]))
    return [match for _, match in matches[:MAX_MATCHES]]
