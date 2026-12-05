"""Extract slide text from a public PowerPoint Open XML document."""

from io import BytesIO
from pathlib import PurePosixPath
import posixpath
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
DC = "http://purl.org/dc/elements/1.1/"
MAX_XML = 1024 * 1024
MAX_SLIDES = 300


def load_xml(package, path):
    with package.open(path) as file:
        data = file.read(MAX_XML + 1)
    if len(data) > MAX_XML:
        raise ValueError("PowerPoint XML part exceeded size limit.")
    return ElementTree.fromstring(data)


def parse_bytes(data, url):
    try:
        with ZipFile(BytesIO(data)) as package:
            root = load_xml(package, "ppt/presentation.xml")
            relationships = load_xml(package, "ppt/_rels/presentation.xml.rels")
            targets = {
                rel.get("Id"): rel.get("Target")
                for rel in relationships
                if rel.get("Type", "").endswith("/slide") and rel.get("TargetMode") != "External"
            }
            slide_ids = root.findall(f"./{{{P}}}sldIdLst/{{{P}}}sldId")
            if not 0 < len(slide_ids) <= MAX_SLIDES:
                raise ValueError("PowerPoint presentation has an unsupported slide count.")

            slides = []
            text_size = 0
            for order, entry in enumerate(slide_ids, 1):
                target = targets[entry.get(f"{{{R}}}id")]
                part = target.lstrip("/") if target.startswith("/") else posixpath.normpath("ppt/" + target)
                if not part.startswith("ppt/slides/") or ".." in PurePosixPath(part).parts:
                    raise ValueError("Invalid PowerPoint slide relationship.")
                slide = load_xml(package, part)
                text = " ".join(node.text for node in slide.iter(f"{{{A}}}t") if node.text)
                text_size += len(text)
                if text_size > 4 * MAX_XML:
                    raise ValueError("PowerPoint slide text exceeded size limit.")
                slides.append({"order": order, "content": text, "images": []})

            title = ""
            if "docProps/core.xml" in package.namelist():
                title = load_xml(package, "docProps/core.xml").findtext(f"{{{DC}}}title", "")
    except (BadZipFile, KeyError, TypeError, ElementTree.ParseError, RuntimeError) as error:
        raise ValueError("The document is not a readable PowerPoint presentation.") from error
    filename = PurePosixPath(unquote(urlsplit(url).path)).stem
    return {
        "source_url": url, "title": title.strip() or filename or "PowerPoint",
        "format": "pptx", "slides": slides,
    }
