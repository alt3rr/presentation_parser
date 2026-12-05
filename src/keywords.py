"""Normalize topics and share lexical concepts across discovery and search."""

import re


STOP_WORDS = {"что", "такое", "это", "про", "о", "об", "the", "what", "is", "about"}
OOP_WORDS = {"ооп", "oop"}


def topic_terms(topic):
    words = re.findall(r"[^\W_]+", topic.casefold())
    return list(dict.fromkeys(word for word in words if word not in STOP_WORDS))


def topic_groups(topic):
    words = topic_terms(topic)
    oop_phrase = {"object", "oriented", "programming"}
    if OOP_WORDS.intersection(words) or oop_phrase <= set(words):
        aliases = OOP_WORDS | (oop_phrase if oop_phrase <= set(words) else set())
        return [(word,) for word in words if word not in aliases] + [
            ("ооп", "oop", "object oriented programming"),
        ]
    return [(word,) for word in words]


def topic_patterns(topic):
    return [
        re.compile(
            r"(?<![^\W_])(?:" + "|".join(
                r"[\W_]+".join(re.escape(word) for word in term.split()) for term in group
            ) + r")(?![^\W_])",
            re.IGNORECASE,
        )
        for group in topic_groups(topic)
    ]


