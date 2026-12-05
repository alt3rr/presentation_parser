"""Discover and parse presentations for a topic."""

from src import catalog
from src.highlights import slide_highlights
from src.keywords import topic_patterns, topic_variants
from src.matches import matching_slides
from src.parser import parse_presentation
from src.search import search_presentations
from src.web_discovery import document_matches


def parse_topic(topic, limit=5, *, progress=None, new_only=False, log=None):
    def note(message):
        if log is not None:
            log(message)

    if progress is not None:
        progress("searching")
    variants = topic_variants(topic)
    if len(variants) > 1:
        note(f"Английская формулировка: {variants[-1]}")
    patterns = [topic_patterns(variant) for variant in variants]
    if new_only:
        note("Режим «Только новые»: сохранённые ссылки будут пропущены.")
    else:
        note("Проверяем совпадения в локальном каталоге.")
    candidates = search_presentations(topic, 20) if not new_only and catalog.DATABASE.is_file() else []
    results = []
    accepted = 0
    for candidate in candidates:
        url = candidate["url"]
        try:
            presentation = catalog.cached_presentation(url)
            if presentation is None:
                note(f"В каталоге есть индекс «{candidate['title']}». Загружаем исходную презентацию.")
                presentation = parse_presentation(url)
        except (OSError, ValueError) as error:
            results.append({**candidate, "error": str(error)})
            note(f"Ошибка при проверке «{candidate['title']}»: {error}")
        else:
            if any(document_matches(presentation, variant) for variant in patterns):
                results.append({**candidate, "presentation": presentation})
                accepted += 1
                note(f"Из каталога: «{candidate['title']}».")
                if accepted == limit:
                    break
            else:
                note(f"Пропущено: «{candidate['title']}» — слова темы не встретились рядом в заголовке или на слайде.")
    if not new_only:
        note(f"В локальном каталоге подошло: {accepted}.")
    remaining = limit - accepted
    warning = None
    excluded = catalog.saved_urls() if new_only else {candidate["url"] for candidate in candidates}
    if remaining:
        if progress is not None:
            progress("collecting")
        note(f"Ищем в интернете. Нужно ещё: {remaining}.")
        try:
            options = {"log": note} if log is not None else {}
            new_results = catalog.index_web(topic, remaining, exclude=excluded, **options)
        except OSError as error:
            warning = str(error)
            note(f"Ошибка веб-поиска: {error}")
        else:
            results.extend(new_results)
            excluded = excluded.union(result["url"] for result in new_results)
            remaining -= len(new_results)
            note(f"Подошло из веб-выдачи и открытых каталогов: {len(new_results)}.")
    else:
        note("Локального каталога хватило для запрошенного числа презентаций.")
    if remaining:
        note("Дополнительно проверяем поиск Speaker Deck.")
        try:
            indexing = catalog.index_catalog(remaining, topic, exclude=excluded)
        except OSError as error:
            note(f"Ошибка поиска Speaker Deck: {error}")
            if not results:
                raise
            warning = "; ".join(filter(None, (warning, str(error))))
        else:
            results.extend(indexing["discovered"])
            results.extend({"title": error["url"], **error} for error in indexing["errors"])
            warning = "; ".join(filter(None, (warning, indexing.get("warning"))))
            note(f"Подошло из Speaker Deck: {len(indexing['discovered'])}. Ошибок загрузки: {len(indexing['errors'])}.")
    for result in results:
        if "presentation" in result:
            matches = matching_slides(topic, result["presentation"])
            if matches:
                result["matches"] = matches
    report = {"topic": topic.strip(), "results": results}
    highlights = slide_highlights(results)
    if highlights:
        report["highlights"] = highlights
    if len(variants) > 1:
        report["query_translation"] = variants[-1]
    if warning:
        report["warning"] = warning
    total = sum("presentation" in item for item in results)
    note(f"Готово. Подходящих презентаций: {total} из {limit}.")
    return report
