"""Discover and parse presentations for a topic."""

from src import catalog
from src.highlights import slide_highlights
from src.keywords import topic_patterns, topic_variants, wants_lecture
from src.matches import matching_slides
from src.parser import parse_presentation
from src.query_planning import alternate_formulations
from src.relevance import related_evidence, relevance_patterns
from src.search import search_presentations
from src.translation import RUSSIAN
from src.web_discovery import document_matches, is_lecture


def refresh_previews(url, deck, note):
    if deck.get("format") not in {"theslide", "ppt-online"} or any(
        "preview_url" in slide for slide in deck["slides"]
    ):
        return deck
    try:
        updated = parse_presentation(url)
        if updated.get("format") == deck["format"]:
            catalog.index_presentation(updated)
            return updated
    except (OSError, ValueError) as error:
        note(f"Не удалось обновить изображения «{deck['title']}»: {error}")
    return deck


def parse_topic(topic, limit=5, *, progress=None, new_only=False, log=None):
    def note(message):
        if log is not None:
            log(message)

    if progress is not None:
        progress("searching")
    variants = topic_variants(topic)
    if len(variants) > 1:
        note(f"Английская формулировка: {variants[-1]}")
    elif RUSSIAN.search(topic):
        note("Локальная модель не дала английскую формулировку. Ищем по исходному запросу.")
    patterns = [topic_patterns(variant) for variant in variants]
    lecture = wants_lecture(topic)
    alternate_queries = [query for variant in variants for query in alternate_formulations(variant)]
    alternatives = relevance_patterns((*variants, *alternate_queries))
    if alternate_queries:
        note("Если основной поиск ничего не найдёт, проверим формулировки: " + ", ".join(alternate_queries) + ".")
    nearby = {}

    def consider(deck, url=None, title=None):
        evidence = related_evidence(deck, alternatives)
        if evidence is None:
            return False
        url = url or deck["source_url"]
        score, terms = evidence
        if url not in nearby or score > nearby[url][0]:
            nearby[url] = score, {
                "title": title or deck["title"], "url": url, "presentation": deck, "matched_terms": terms,
            }
        return True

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
            else:
                presentation = refresh_previews(url, presentation, note)
        except (OSError, ValueError) as error:
            results.append({**candidate, "error": str(error)})
            note(f"Ошибка при проверке «{candidate['title']}»: {error}")
        else:
            if lecture and not is_lecture(presentation):
                note(f"Пропущено: «{candidate['title']}» — формат лекции не подтверждён.")
            elif any(document_matches(presentation, variant, opening_only=lecture) for variant in patterns):
                results.append({**candidate, "presentation": presentation})
                accepted += 1
                note(f"Из каталога: «{candidate['title']}».")
                if accepted == limit:
                    break
            elif consider(presentation, url, candidate["title"]):
                note(f"В каталоге есть близкая по теме презентация «{candidate['title']}».")
            else:
                note(f"Пропущено: «{candidate['title']}» — слова темы не встретились рядом в заголовке или на слайде.")
    if not new_only:
        note(f"В локальном каталоге подошло: {accepted}.")
    remaining = limit - accepted
    warning = None
    excluded = catalog.saved_urls() if new_only else {candidate["url"] for candidate in candidates}
    if new_only:
        note(f"Ссылок в каталоге, исключённых из поиска: {len(excluded)}.")
    if remaining:
        if progress is not None:
            progress("collecting")
        note(f"Ищем в интернете. Нужно ещё: {remaining}.")
        try:
            options = {"log": note} if log is not None else {}
            new_results = catalog.index_web(topic, remaining, exclude=excluded, on_partial=consider, **options)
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
            indexing = catalog.index_catalog(remaining, topic, exclude=excluded, on_partial=consider)
        except OSError as error:
            note(f"Ошибка поиска Speaker Deck: {error}")
            if not results and not nearby:
                raise
            warning = "; ".join(filter(None, (warning, str(error))))
        else:
            results.extend(indexing["discovered"])
            results.extend({"title": error["url"], **error} for error in indexing["errors"])
            warning = "; ".join(filter(None, (warning, indexing.get("warning"))))
            note(f"Подошло из Speaker Deck: {len(indexing['discovered'])}. Ошибок загрузки: {len(indexing['errors'])}.")
    total = sum("presentation" in item for item in results)
    report = {"topic": topic.strip(), "results": results}
    related = []
    if not total and nearby:
        ranked = sorted(nearby.values(), key=lambda entry: (entry[0], entry[1]["url"]), reverse=True)
        related = [item for _, item in ranked[:limit]]
        report["related_presentations"] = related
    for result in [*results, *related]:
        if "presentation" in result:
            evidence = result.get("matched_terms")
            matches = matching_slides(
                topic, result["presentation"], variants=(" ".join(evidence),) if evidence else variants,
            )
            if matches:
                result["matches"] = matches
    highlights = slide_highlights(results)
    if highlights:
        report["highlights"] = highlights
    if len(variants) > 1:
        report["query_translation"] = variants[-1]
    if warning:
        report["warning"] = warning
    note(f"Готово. Подходящих презентаций: {total} из {limit}.")
    if related:
        note(f"Показываем ближайшие по теме презентации: {len(related)}.")
    return report
