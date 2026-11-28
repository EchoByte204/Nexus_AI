import io
import re
from dataclasses import dataclass
from pathlib import PurePath
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
from zlib import error as ZipCompressionError

from defusedxml.common import DefusedXmlException
from pypdf import PdfReader

from .office import html_text, office_sections

MAX_UPLOAD = 12 * 1024 * 1024
MAX_TEXT = 600_000
MAX_PAGES = 250
MAX_CHUNK = 1200
IMAGE_FORMATS = {".png", ".jpg", ".jpeg"}
EXTENSIONS = {".txt", ".md", ".pdf", ".csv", ".json", ".docx", ".pptx", ".html", ".htm", ".py", ".js", ".ts", ".sql"} | IMAGE_FORMATS
FORMAT_NAMES = "TXT, Markdown, PDF, CSV, JSON, DOCX, PPTX, HTML, PNG, JPEG, Python, JavaScript, TypeScript, or SQL"


class DocumentError(ValueError):
    pass


@dataclass(frozen=True)
class Passage:
    location: str
    body: str


def validate_name(name: str) -> str:
    name = name.strip()
    if (
        not name or len(name) > 180 or name in {".", ".."}
        or any(c in name for c in ("/", "\\", ":"))
        or any(ord(c) < 32 or ord(c) == 127 for c in name)
    ):
        raise DocumentError("Use a filename without a path or control characters.")
    if PurePath(name).suffix.lower() not in EXTENSIONS:
        raise DocumentError(f"Upload a {FORMAT_NAMES} file.")
    return name


def iter_pdf(data: bytes):
    if not data.startswith(b"%PDF-"):
        raise DocumentError("This file does not have a PDF header.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentError("Upload an unlocked copy of this PDF.")
        if len(reader.pages) > MAX_PAGES:
            raise DocumentError(f"PDFs may contain up to {MAX_PAGES} pages.")
        for index, page in enumerate(reader.pages, 1):
            yield f"Page {index}", page.extract_text() or ""
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError("The PDF could not be read. Try another copy.") from exc


def extract(name: str, data: bytes) -> list[Passage]:
    if not data:
        raise DocumentError("The file is empty.")
    extension = PurePath(name).suffix.lower()
    if extension in IMAGE_FORMATS:
        raise DocumentError("Enable Visual extraction to index a PNG or JPEG.")
    prefix = "Line"
    if extension == ".pdf":
        pages = iter_pdf(data)
    elif extension in {".docx", ".pptx"}:
        pages = office_sections(data, presentation=extension == ".pptx")
        prefix = "Paragraph"
    else:
        try:
            decoded = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DocumentError("Save the file as UTF-8 and upload it again.") from exc
        if "\x00" in decoded:
            raise DocumentError("The file contains binary data.")
        if extension in {".html", ".htm"}:
            decoded = html_text(decoded)
            prefix = "Extracted line"
        pages = iter((("", decoded),))
    passages = []
    total = 0
    try:
        for location, content in pages:
            total += len(content)
            if total > MAX_TEXT:
                raise DocumentError("This document has too much text. Split it into smaller files.")
            passages.extend(split_passages(content, location, prefix))
    except (BadZipFile, KeyError, ParseError, DefusedXmlException, RuntimeError, ZipCompressionError):
        raise DocumentError("The Office file could not be read. Try saving a new copy.") from None
    except ValueError as exc:
        raise DocumentError(str(exc)) from exc
    if not passages:
        raise DocumentError("No text was found. For a scanned PDF, upload a searchable copy.")
    return passages


def split_passages(content: str, page: str, prefix: str) -> list[Passage]:
    passages = []
    batch: list[str] = []
    first = last = 0
    length = 0

    def flush():
        nonlocal length
        if batch:
            location = page or (f"{prefix}s {first}–{last}" if first != last else f"{prefix} {first}")
            passages.append(Passage(location, "\n".join(batch)))
            batch.clear()
            length = 0

    for number, line in enumerate(content.splitlines(), 1):
        cleaned = line.strip()
        if not cleaned:
            if length >= 420:
                flush()
            continue
        if length >= 420 and re.match(r"^#{1,6}\s", cleaned):
            flush()
        for start in range(0, len(cleaned), MAX_CHUNK):
            part = cleaned[start : start + MAX_CHUNK]
            if length + len(part) + (1 if batch else 0) > MAX_CHUNK:
                flush()
            if not batch:
                first = number
            last = number
            length += len(part) + (1 if batch else 0)
            batch.append(part)
    flush()
    return passages
