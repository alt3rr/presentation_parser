"""Render presentation and collection reports as Markdown."""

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


def deck_lines(deck, level):
    heading = "#" * level
    yield f"{heading} {plain(deck['title'])}"
    yield ""
    yield link("Источник", deck["source_url"])
    yield ""
    for slide in deck["slides"]:
        yield f"{heading}# Слайд {slide['order']}"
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
        for item in report["results"]:
            if "presentation" in item:
                lines.extend(deck_lines(item["presentation"], 2))
            else:
                lines.extend([
                    f"## {plain(item['title'])}", "",
                    link("Источник", item["url"]), "",
                    f"Ошибка: {plain(item['error'])}", "",
                ])
        if not report["results"]:
            lines.extend(["Презентации не найдены.", ""])
    else:
        lines = ["# Пополнение каталога", "", f"Сохранено презентаций: {report['indexed']}.", ""]
        for error in report["errors"]:
            lines.append(f"- {link('Источник', error['url'])}: {plain(error['error'])}")
    if report.get("warning"):
        lines.extend(["", f"Предупреждение: {plain(report['warning'])}"])
    return "\n".join(lines).rstrip() + "\n"
