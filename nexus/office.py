import io
import re
from html.parser import HTMLParser
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SLIDE = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
RELATION = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MAX_XML = 2 * 1024**2
MAX_SLIDES = 250


def read_xml(archive: ZipFile, entry: str):
    item = archive.getinfo(entry)
    if item.file_size > MAX_XML:
        raise ValueError("The document's XML exceeds the extraction limit.")
    with archive.open(item) as file:
        data = file.read(MAX_XML + 1)
    if len(data) > MAX_XML:
        raise ValueError("The document's XML exceeds the extraction limit.")
    return fromstring(data, forbid_dtd=True)


def paragraph_text(root, namespace: str) -> str:
    return "\n".join(
        "".join(node.text or "" for node in paragraph.iter(namespace + "t"))
        for paragraph in root.iter(namespace + "p")
    )


def office_sections(data: bytes, *, presentation: bool):
    with ZipFile(io.BytesIO(data)) as archive:
        if not presentation:
            yield "", paragraph_text(read_xml(archive, "word/document.xml"), WORD)
            return
        deck = read_xml(archive, "ppt/presentation.xml")
        relationships = read_xml(archive, "ppt/_rels/presentation.xml.rels")
        paths = {node.get("Id"): node.get("Target", "") for node in relationships
                 if node.get("TargetMode") != "External"}
        slides = list(deck.iter(SLIDE + "sldId"))
        if len(slides) > MAX_SLIDES:
            raise ValueError("The presentation contains more than 250 slides.")
        for number, node in enumerate(slides, 1):
            path = paths.get(node.get(RELATION + "id"), "")
            if not re.fullmatch(r"slides/slide\d+\.xml", path):
                raise ValueError("The presentation contains an unsupported slide reference.")
            yield f"Slide {number}", paragraph_text(read_xml(archive, "ppt/" + path), DRAWING)


class VisibleText(HTMLParser):
    line_tags = ("h1", "h2", "h3", "h4", "h5", "h6", "br", "p", "li", "pre", "div", "tr")
    ignored = ("script", "style", "template", "noscript", "head")

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skip: list[str] = []

    def handle_starttag(self, tag, _attrs):
        if tag in self.ignored:
            self.skip.append(tag)
        elif not self.skip and tag in self.line_tags:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()
        elif not self.skip and tag in self.line_tags:
            self.parts.append("\n")
        elif not self.skip and tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(decoded: str) -> str:
    parser = VisibleText()
    parser.feed(decoded)
    parser.close()
    return "".join(parser.parts)
