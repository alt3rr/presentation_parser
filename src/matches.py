"""Find slides that explain a topic match and provide short excerpts."""

from src.keywords import topic_patterns, topic_variants

MAX_MATCHES = 3
EXCERPT_LENGTH = 180


def matching_slides(topic, presentation):
    alternatives = [patterns for variant in topic_variants(topic) if (patterns := topic_patterns(variant))]
    if not alternatives:
        return []

    matches = []
    for slide in presentation["slides"]:
        text = " ".join(slide["content"].split())
        variants = [
            (len(patterns), [match for pattern in patterns if (match := pattern.search(text))])
            for patterns in alternatives
        ]
        size, hits = max(variants, key=lambda variant: (len(variant[1]) / variant[0], len(variant[1])))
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
        matches.append((len(hits) / size, {"order": slide["order"], "excerpt": excerpt}))

    matches.sort(key=lambda hit: (-hit[0], hit[1]["order"]))
    return [match for _, match in matches[:MAX_MATCHES]]
