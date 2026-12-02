import re
from typing import List
from docx import Document as DocxDocument


def extract_text_from_file(file, file_type: str) -> str:
    """Extract text from PDF, DOCX, or TXT with garbage detection."""
    from django.conf import settings
    from tempfile import SpooledTemporaryFile
    from django.core.exceptions import ValidationError

    # Remote storage streams need not support seeking. Bound disk use as well as memory.
    with (
        file.open("rb") as source,
        SpooledTemporaryFile(max_size=1024 * 1024) as stream,
    ):
        for chunk in source.chunks(65536):
            if stream.tell() + len(chunk) > settings.DOCUMENT_MAX_BYTES:
                raise ValidationError("Document exceeds the read limit.")
            stream.write(chunk)
        stream.seek(0)
        if file_type == "txt":
            return stream.read().decode("utf-8-sig", errors="replace").strip()
        if file_type == "docx":
            return "\n".join(p.text for p in DocxDocument(stream).paragraphs).strip()
        if file_type == "pdf":
            import pdfplumber

            with pdfplumber.open(stream) as pdf:
                text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            if _is_garbage(text):
                stream.seek(0)
                text = _extract_pdf_fallback(stream)
            return text.strip()
    return ""


def _is_garbage(text: str, threshold: float = 0.4) -> bool:
    """Detect if extracted text is garbage (scanned PDF, encoding issues)."""
    if not text.strip():
        return True
    alpha = len(re.findall(r"[a-zA-Z0-9\s]", text))
    return alpha / len(text) < threshold if len(text) > 50 else False


def _extract_pdf_fallback(stream) -> str:
    """Fallback: extract text via pdfminer directly with aggressive settings."""
    try:
        from pdfminer.high_level import extract_text

        return extract_text(stream)
    except Exception:
        return ""


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> List[str]:
    """Split text into overlapping chunks."""
    words = text.split()
    chunks = []
    i = 0
    while i < len(words):
        chunk = " ".join(words[i : i + chunk_size])
        chunks.append(chunk)
        i += chunk_size - overlap
        if i >= len(words) and chunk:
            break
    return chunks
