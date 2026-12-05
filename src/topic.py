"""Discover and parse presentations for a topic."""

from src import catalog
from src.matches import matching_slides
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
    warning = None
    excluded = {candidate["url"] for candidate in candidates}
    if remaining:
        if progress is not None:
            progress("collecting")
        try:
            new_results = catalog.index_web(topic, remaining, exclude=excluded)
        except OSError as error:
            warning = str(error)
        else:
            results.extend(new_results)
            excluded.update(result["url"] for result in new_results)
            remaining -= len(new_results)
    if remaining:
        try:
            indexing = catalog.index_catalog(remaining, topic, exclude=excluded)
        except OSError as error:
            if not results:
                raise
            warning = "; ".join(filter(None, (warning, str(error))))
        else:
            results.extend(indexing["discovered"])
            results.extend({"title": error["url"], **error} for error in indexing["errors"])
            warning = "; ".join(filter(None, (warning, indexing.get("warning"))))
    for result in results:
        if "presentation" in result:
            matches = matching_slides(topic, result["presentation"])
            if matches:
                result["matches"] = matches
    report = {"topic": topic.strip(), "results": results}
    if warning:
        report["warning"] = warning
    return report
