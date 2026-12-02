"""Bound and parse untrusted uploads before recording a new intended revision."""

from io import BytesIO
from zipfile import BadZipFile, ZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from docx import Document as WordDocument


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


def upload_text(data, kind):
    if len(data) > settings.DOCUMENT_MAX_BYTES:
        raise InvalidUpload("Document exceeds the upload size limit.")
    try:
        if kind == "txt":
            text = validate_text(data)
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
            text = "\n".join(p.text for p in WordDocument(BytesIO(data)).paragraphs)
        elif kind == "pdf":
            import pdfplumber
            from pdfminer.pdfpage import PDFPage
            from itertools import islice

            if not data.startswith(b"%PDF-"):
                raise ValueError
            pages = PDFPage.get_pages(BytesIO(data))
            if (
                next(islice(pages, settings.DOCUMENT_MAX_PDF_PAGES, None), None)
                is not None
            ):
                raise InvalidUpload("Document exceeds the PDF page limit.")
            with pdfplumber.open(BytesIO(data)) as pdf:
                text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        else:
            raise ValueError
    except ValidationError:
        raise
    except Exception:
        raise InvalidUpload("Invalid document for the selected file type.") from None
    if not text.strip():
        raise InvalidUpload("Document contains no extractable text.")
    return text.strip()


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
