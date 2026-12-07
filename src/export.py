"""Render presentation and collection reports for reading and sharing."""

from html import escape
import re
from urllib.parse import quote, urlsplit


def plain(value):
    text = " ".join(str(value).split())
    text = re.sub(r"([\\`*_{}\[\]<>#!|~])", r"\\\1", text)
    return re.sub(r"^(\d*)([.+()=-])", r"\1\\\2", text)


def link(label, url):
    parts = urlsplit(url)
    if parts.scheme in {"http", "https"} and parts.netloc:
        href = quote(url, safe=":/?&=+%@#;,[]")
        return f"[{label}](<{href}>)"
    return plain(label)


def deck_lines(deck, level, matches=(), matched_terms=()):
    heading = "#" * level
    yield f"{heading} {plain(deck['title'])}"
    yield ""
    yield link("Источник", deck["source_url"])
    yield ""
    if matched_terms:
        yield "Совпали слова темы: " + plain(", ".join(matched_terms))
        yield ""
    if matches:
        yield "Слайды по теме:"
        yield ""
        for match in matches:
            yield f"- Слайд {match['order']}: {plain(match['excerpt'])}"
        yield ""
    for slide in deck["slides"]:
        yield f"{heading}# Слайд {slide['order']}"
        yield ""
        if slide.get("page_url"):
            yield link("Страница PDF", slide["page_url"])
            yield ""
        if slide.get("preview_url"):
            yield link("Изображение слайда", slide["preview_url"])
            yield ""
        if slide.get("text_source") == "ocr":
            yield "Распознано с изображения."
            yield ""
        yield plain(slide["content"]) or "Текст недоступен."
        if slide["images"]:
            yield ""
            for number, image in enumerate(slide["images"], start=1):
                yield "- " + link(f"Изображение {number}", image)
        yield ""


def to_markdown(report):
    if "slides" in report:
        lines = list(deck_lines(report, 1))
    elif "results" in report:
        lines = [f"# {plain(report['topic'])}", ""]
        if report.get("query_translation"):
            lines.extend([f"Английская формулировка: {plain(report['query_translation'])}", ""])
        if report.get("highlights"):
            lines.extend(["## Ключевые фрагменты", ""])
            for item in report["highlights"]:
                source = link("Источник", item["source_url"])
                lines.extend([
                    f"> {plain(item['excerpt'])}", "",
                    f"{plain(item['title'])} · слайд {item['order']} · {source}", "",
                ])
        for item in report["results"]:
            if "presentation" in item:
                lines.extend(deck_lines(item["presentation"], 2, item.get("matches", ())))
            else:
                lines.extend([
                    f"## {plain(item['title'])}", "",
                    link("Источник", item["url"]), "",
                    f"Ошибка: {plain(item['error'])}", "",
                ])
        if report.get("related_presentations"):
            lines.extend(["## Похожие презентации", ""])
            for item in report["related_presentations"]:
                lines.extend(deck_lines(item["presentation"], 3, item.get("matches", ()), item["matched_terms"]))
        elif not report["results"]:
            lines.extend(["Презентации не найдены.", ""])
        if report.get("related_articles"):
            lines.extend(["## Справочные статьи по теме", ""])
            lines.extend("- " + link(plain(item["title"]), item["url"]) for item in report["related_articles"])
            lines.append("")
    else:
        lines = ["# Пополнение каталога", "", f"Сохранено презентаций: {report['indexed']}.", ""]
        for item in report.get("topics", ()):
            lines.append(f"- {plain(item['topic'])}: {item['indexed']}")
        for error in report["errors"]:
            label = link("Источник", error["url"]) if error.get("url") else plain(error.get("topic", "Поиск"))
            lines.append(f"- {label}: {plain(error['error'])}")
    if report.get("warning"):
        lines.extend(["", f"Предупреждение: {plain(report['warning'])}"])
    return "\n".join(lines).rstrip() + "\n"


def html_link(label, url):
    parts = urlsplit(url)
    if parts.scheme in {"http", "https"} and parts.netloc:
        return f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'
    return escape(label)


def html_deck(deck, prefix, matches=(), heading=True, matched_terms=()):
    parts = [f'<section id="{prefix}">']
    if heading:
        tag = "h3" if matched_terms else "h2"
        parts.append(f"<{tag}>{escape(deck['title'])}</{tag}>")
    parts.append(f"<p>{html_link('Источник', deck['source_url'])}</p>")
    if matched_terms:
        parts.append(f"<p>Совпали слова темы: {escape(', '.join(matched_terms))}</p>")
    if matches:
        parts.append("<h3>Слайды по теме</h3><ul>")
        for match in matches:
            order = int(match["order"])
            parts.append(
                f'<li><a href="#{prefix}-slide-{order}">Слайд {order}</a>: {escape(match["excerpt"])}</li>'
            )
        parts.append("</ul>")
    for slide in deck["slides"]:
        order = int(slide["order"])
        parts.append(f'<article id="{prefix}-slide-{order}"><h3>Слайд {order}</h3>')
        if slide.get("page_url"):
            parts.append(f"<p>{html_link('Страница PDF', slide['page_url'])}</p>")
        preview = slide.get("preview_url")
        if preview and urlsplit(preview).scheme == "https" and urlsplit(preview).netloc:
            parts.append(
                f'<img class="slide-image" src="{escape(preview, quote=True)}" alt="Слайд {order}" loading="lazy" referrerpolicy="no-referrer">'
            )
        if slide.get("text_source") == "ocr":
            parts.append("<p><small>Распознано с изображения</small></p>")
        parts.append(f'<p class="slide-text">{escape(slide["content"]) or "Текст недоступен."}</p>')
        if slide["images"]:
            links = ", ".join(
                html_link(f"Изображение {number}", url)
                for number, url in enumerate(slide["images"], start=1)
            )
            parts.append(f"<p>{links}</p>")
        parts.append("</article>")
    parts.append("</section>")
    return parts


def to_html(report):
    if "slides" in report:
        title = report["title"]
        content = html_deck(report, "deck-1", heading=False)
    elif "results" in report:
        title = report["topic"]
        content = []
        if report.get("query_translation"):
            content.append(f"<p>Английская формулировка: {escape(report['query_translation'])}</p>")
        if report.get("highlights"):
            slide_links = {
                item["url"]: number for number, item in enumerate(report["results"], start=1)
                if "presentation" in item
            }
            content.append("<section><h2>Ключевые фрагменты</h2>")
            for item in report["highlights"]:
                number = slide_links.get(item["url"])
                order = int(item["order"])
                label = f"{item['title']} · слайд {order}"
                target = (
                    f'<a href="#deck-{number}-slide-{order}">{escape(label)}</a>'
                    if number else html_link(label, item["source_url"])
                )
                content.append(
                    f"<figure><blockquote>{escape(item['excerpt'])}</blockquote>"
                    f"<figcaption>{target} · {html_link('Источник', item['source_url'])}</figcaption></figure>"
                )
            content.append("</section>")
        if report["results"]:
            content.append('<nav aria-label="Презентации"><ul>')
            for number, item in enumerate(report["results"], start=1):
                label = item["presentation"]["title"] if "presentation" in item else item["title"]
                content.append(f'<li><a href="#deck-{number}">{escape(label)}</a></li>')
            content.append("</ul></nav>")
        elif not report.get("related_presentations"):
            content.append("<p>Презентации не найдены.</p>")
        for number, item in enumerate(report["results"], start=1):
            prefix = f"deck-{number}"
            if "presentation" in item:
                content.extend(html_deck(item["presentation"], prefix, item.get("matches", ())))
            else:
                content.append(
                    f'<section id="{prefix}"><h2>{escape(item["title"])}</h2>'
                    f'<p>{html_link("Источник", item["url"])}</p>'
                    f'<p>Ошибка: {escape(item["error"])}</p></section>'
                )
        if report.get("related_presentations"):
            content.append("<section><h2>Похожие презентации</h2>")
            for number, item in enumerate(report["related_presentations"], start=1):
                content.extend(html_deck(
                    item["presentation"], f"related-{number}", item.get("matches", ()),
                    matched_terms=item["matched_terms"],
                ))
            content.append("</section>")
        if report.get("related_articles"):
            content.append("<section><h2>Справочные статьи по теме</h2><ul>")
            content.extend(f"<li>{html_link(item['title'], item['url'])}</li>" for item in report["related_articles"])
            content.append("</ul></section>")
    else:
        title = "Пополнение каталога"
        content = [f"<p>Сохранено презентаций: {int(report['indexed'])}.</p>"]
        for item in report.get("topics", ()):
            content.append(f"<p>{escape(item['topic'])}: {int(item['indexed'])}</p>")
        for error in report["errors"]:
            label = html_link("Источник", error["url"]) if error.get("url") else escape(error.get("topic", "Поиск"))
            content.append(f"<p>{label}: {escape(error['error'])}</p>")
    if report.get("warning"):
        content.append(f"<p>Предупреждение: {escape(report['warning'])}</p>")
    body = "\n".join(content)
    title = escape(title)
    return f"""<!doctype html>
<html lang="ru">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body {{color:#172620;background:#f2f5ef;font:1rem/1.6 system-ui,sans-serif;margin:0}}
main {{max-width:760px;margin:auto;padding:3rem 1.25rem}}
h1,h2,h3 {{line-height:1.2}}
a {{color:#12593d;overflow-wrap:anywhere}}
section {{margin-top:2rem}}
article {{background:white;border:1px solid #d5ded4;border-radius:.5rem;padding:1rem;margin:1rem 0}}
article h3 {{margin-top:0}} .slide-text {{white-space:pre-wrap;overflow-wrap:anywhere}}
.slide-image {{display:block;max-width:100%;height:auto}}
figure {{margin:1rem 0}} blockquote {{margin:0;border-left:3px solid #12593d;padding-left:1rem}}
figcaption {{font-size:.875rem;margin-top:.25rem}}
:target {{outline:2px solid #12593d;outline-offset:3px}}
@media print {{body,article {{background:white}} main {{padding:0}} article {{break-inside:avoid}}}}
</style>
<main>
<h1>{title}</h1>
{body}
</main>
</html>
"""
