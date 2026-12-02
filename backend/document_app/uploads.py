"""Bound and parse untrusted uploads before recording a new intended revision."""

import re
from io import BytesIO
from itertools import islice
from zipfile import BadZipFile, ZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from docx import Document as WordDocument

from .chunking import Block


class InvalidUpload(ValidationError):
    """Only fixed, public validation messages may be stored on a failed job."""


def validate_text(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InvalidUpload("Invalid document for the selected file type.") from None
    if any(ord(c) < 32 and c not in "\r\n\t\f" for c in text) or data.startswith(
        (b"%PDF-", b"PK\x03\x04", b"GIF87a", b"GIF89a")
    ):
        raise InvalidUpload("Invalid document for the selected file type.")
    if not text.strip():
        raise InvalidUpload("Document contains no extractable text.")
    return text


def _heading_level(paragraph) -> int:
    try:
        name = (paragraph.style.name or "").strip().lower()
    except Exception:
        return 0
    if name == "title":
        return 1
    match = re.match(r"heading\s*([1-6])", name)
    return int(match.group(1)) if match else 0


def _section(headings: list[tuple[int, str]]) -> str:
    return " > ".join(text for _, text in headings)


def _docx_blocks(data: bytes) -> list[Block]:
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = WordDocument(BytesIO(data))
    blocks: list[Block] = []
    headings: list[tuple[int, str]] = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            if not text:
                continue
            level = _heading_level(paragraph)
            if level:
                while headings and headings[-1][0] >= level:
                    headings.pop()
                headings.append((level, text))
                blocks.append(
                    Block(text=text, section=_section(headings), kind="heading")
                )
            else:
                blocks.append(Block(text=text, section=_section(headings)))
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            rows = []
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    rows.append(" | ".join(cells))
            if rows:
                blocks.append(
                    Block(
                        text="\n".join(rows),
                        section=_section(headings),
                        kind="table",
                    )
                )
    return blocks


def _txt_blocks(text: str) -> list[Block]:
    blocks: list[Block] = []
    headings: list[tuple[int, str]] = []
    section = ""
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        lines = paragraph.splitlines()
        match = re.match(r"^(#{1,6})\s+(.*)$", lines[0])
        if match:
            level = len(match.group(1))
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, match.group(2).strip()))
            section = _section(headings)
            blocks.append(Block(text=match.group(2).strip(), section=section, kind="heading"))
            rest = "\n".join(lines[1:]).strip()
            if rest:
                blocks.append(Block(text=rest, section=section))
        else:
            blocks.append(Block(text=paragraph, section=section))
    return blocks


def _looks_like_garbage(text: str, threshold: float = 0.4) -> bool:
    if not text.strip():
        return True
    if len(text) <= 50:
        return False
    printable = len(re.findall(r"[a-zA-Z0-9\s]", text))
    return printable / len(text) < threshold


def _pdf_blocks(data: bytes) -> list[Block]:
    import pdfplumber

    blocks: list[Block] = []
    with pdfplumber.open(BytesIO(data)) as pdf:
        for number, page in enumerate(pdf.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                blocks.append(Block(text=text, page=number))
    if blocks and not all(_looks_like_garbage(block.text) for block in blocks):
        return blocks
    # Scanned or encoding-damaged PDFs: keep whatever pdfminer can recover, but
    # page attribution is no longer reliable.
    try:
        from pdfminer.high_level import extract_text

        fallback = extract_text(BytesIO(data)).strip()
    except Exception:
        fallback = ""
    return [Block(text=fallback)] if fallback else []


def upload_blocks(data: bytes, kind: str) -> list[Block]:
    """Extract structure-preserving blocks after bounded validation."""
    if len(data) > settings.DOCUMENT_MAX_BYTES:
        raise InvalidUpload("Document exceeds the upload size limit.")
    try:
        if kind == "txt":
            text = validate_text(data)
            blocks = _txt_blocks(text)
        elif kind == "docx":
            with ZipFile(BytesIO(data)) as archive:
                if (
                    sum(item.file_size for item in archive.infolist())
                    > settings.DOCUMENT_MAX_DOCX_BYTES
                ):
                    raise InvalidUpload(
                        "Document exceeds the expanded DOCX size limit."
                    )
                if archive.testzip() is not None:
                    raise ValueError
            blocks = _docx_blocks(data)
        elif kind == "pdf":
            from pdfminer.pdfpage import PDFPage

            if not data.startswith(b"%PDF-"):
                raise ValueError
            pages = PDFPage.get_pages(BytesIO(data))
            if (
                next(islice(pages, settings.DOCUMENT_MAX_PDF_PAGES, None), None)
                is not None
            ):
                raise InvalidUpload("Document exceeds the PDF page limit.")
            blocks = _pdf_blocks(data)
        else:
            raise ValueError
    except ValidationError:
        raise
    except Exception:
        raise InvalidUpload("Invalid document for the selected file type.") from None
    if not any(block.text.strip() for block in blocks):
        raise InvalidUpload("Document contains no extractable text.")
    return [block for block in blocks if block.text.strip()]


def upload_text(data: bytes, kind: str) -> str:
    """Flatten extracted blocks for callers that only need plain text."""
    return "\n".join(block.text for block in upload_blocks(data, kind)).strip()


def read_upload(file, kind):
    if file.size > settings.DOCUMENT_MAX_BYTES:
        raise InvalidUpload("Document exceeds the upload size limit.")
    file.seek(0)
    data = file.read(settings.DOCUMENT_MAX_BYTES + 1)
    file.seek(0)
    if len(data) > settings.DOCUMENT_MAX_BYTES:
        raise InvalidUpload("Document exceeds the upload size limit.")
    # Reject cheap format mismatches at admission; parsing and extraction belong to the worker.
    if kind == "txt":
        validate_text(data)
    elif kind == "pdf":
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
            raise InvalidUpload("Invalid PDF document.")
    elif kind == "docx":
        try:
            with ZipFile(BytesIO(data)) as archive:
                if (
                    sum(entry.file_size for entry in archive.infolist())
                    > settings.DOCUMENT_MAX_DOCX_BYTES
                ):
                    raise InvalidUpload(
                        "Document exceeds the expanded DOCX size limit."
                    )
                archive.getinfo("word/document.xml")
        except (KeyError, BadZipFile):
            raise InvalidUpload("Invalid DOCX document.") from None
    else:
        raise InvalidUpload("Unsupported file type.")
    return data
