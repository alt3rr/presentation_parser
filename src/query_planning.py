"""Build alternate formulations from the structure of the user's query."""

import re

from src.keywords import topic_terms


FRAMING = (
    (r"(?:изобретени[еяй]|происхождени[ея]|появлени[ея])", ("история {}", "развитие {}")),
    (r"(?:inventions?|origins?|emergence)(?:\s+of)?", ("{} history", "{} development")),
    (r"(?:влияние|воздействие|эффект)", ("последствия {}", "эффекты {}")),
    (r"(?:effects?|impact|influence)(?:\s+of)?", ("{} effects", "{} impact")),
)


def alternate_formulations(topic):
    cleaned = topic.strip().rstrip("?!.,").casefold()
    for prefix, templates in FRAMING:
        if match := re.fullmatch(prefix + r"\s+(.+)", cleaned):
            subject = match[1]
            if topic_terms(subject):
                return tuple(query for template in templates if (query := template.format(subject)) != cleaned)
    return ()
