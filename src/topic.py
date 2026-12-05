"""Discover and parse presentations for a topic."""

from src import catalog
from src.parser import parse_presentation
from src.search import search_presentations


def parse_topic(topic, limit=5, *, progress=None):
    if progress is not None:
        progress("searching")
    candidates = search_presentations(topic, limit) if catalog.DATABASE.is_file() else []
    results = []
    for candidate in candidates:
        url = candidate["url"]
        try:
            presentation = catalog.cached_presentation(url) or parse_presentation(url)
        except (OSError, ValueError) as error:
            results.append({**candidate, "error": str(error)})
        else:
            results.append({**candidate, "presentation": presentation})
    remaining = limit - sum("presentation" in result for result in results)
    if remaining:
        try:
            if progress is not None:
                progress("collecting")
            indexing = catalog.index_catalog(
                remaining, topic, exclude={candidate["url"] for candidate in candidates}
            )
        except OSError as error:
            if not results:
                raise
            return {"topic": topic.strip(), "results": results, "warning": str(error)}
        results.extend(indexing["discovered"])
        results.extend({"title": error["url"], **error} for error in indexing["errors"])
        if indexing.get("warning"):
            return {"topic": topic.strip(), "results": results, "warning": indexing["warning"]}
    return {"topic": topic.strip(), "results": results}
