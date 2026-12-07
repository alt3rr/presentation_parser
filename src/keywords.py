"""Normalize topics and share lexical concepts across discovery and search."""

import re

from src.translation import english_topic


STOP_WORDS = {
    "что", "такое", "это", "про", "о", "об", "в", "на", "и", "для", "как", "объясни", "по", "из", "к",
    "a", "an", "the", "what", "is", "are", "about", "of", "and", "in", "for", "how", "to", "explain", "on",
}
OOP_WORDS = {"ооп", "oop"}
MATH_WORDS = ("math", "maths", "mathematics")
LECTURE_WORDS = {"lecture", "lectures", "лекция", "лекции", "лекций", "лекцию", "лекциях", "лекциями"}
PRESENTATION_WORDS = {"presentation", "presentations", "slides", "презентация", "презентации", "презентацию", "слайды"}
LECTURE_LABEL = re.compile(r"\b(?:" + "|".join(sorted(LECTURE_WORDS)) + r")\b", re.IGNORECASE)
NOUN_FORM = re.compile(r"([а-яё]{4,}[бвгджзклмнпрстфхцчшщ])(?:ой|е|а|у|и|ы)")


def topic_terms(topic):
    words = re.findall(r"[^\W_]+", topic.casefold())
    return list(dict.fromkeys(word for word in words if word not in STOP_WORDS))


def wants_lecture(topic):
    words = topic_terms(topic)
    return bool(words and (words[0] in LECTURE_WORDS or words[-1] in LECTURE_WORDS))


def subject_forms(word):
    if word in MATH_WORDS:
        return (word, *(alias for alias in MATH_WORDS if alias != word))
    match = NOUN_FORM.fullmatch(word)
    if not match:
        return (word,)
    root = match[1]
    plural = "и" if root.endswith(("г", "к", "х", "ж", "ч", "ш", "щ")) else "ы"
    return tuple(dict.fromkeys((word, *(root + ending for ending in ("а", "е", "у", "ой", plural)))))


def topic_groups(topic):
    words = topic_terms(topic)
    format_words = PRESENTATION_WORDS | LECTURE_WORDS if wants_lecture(topic) else PRESENTATION_WORDS
    words = [word for word in words if word not in format_words] or words
    oop_phrase = {"object", "oriented", "programming"}
    if OOP_WORDS.intersection(words) or oop_phrase <= set(words):
        aliases = OOP_WORDS | (oop_phrase if oop_phrase <= set(words) else set())
        return [subject_forms(word) for word in words if word not in aliases] + [
            ("ооп", "oop", "object oriented programming"),
        ]
    return [subject_forms(word) for word in words]


def topic_variants(topic):
    translated = english_topic(topic)
    if translated and topic_terms(translated) and set(topic_terms(translated)) != set(topic_terms(topic)):
        return (topic, translated)
    return (topic,)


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


