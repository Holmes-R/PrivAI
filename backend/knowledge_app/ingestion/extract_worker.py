"""Bounded extraction worker.

This module is executed in a subprocess so a hostile or pathological file can
be killed without taking down the web process or a worker. It deliberately
imports no Django modules: input and output are JSON on stdin/stdout.

Input::

    {"path": "/tmp/original", "file_type": "pdf", "max_pages": 200,
     "ocr": false, "extractor": "auto"}

Output is a single JSON object. Error messages are fixed strings and never
include document text or parser diagnostics.
"""

from __future__ import annotations

import json
import sys


class ExtractionFailed(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def _read_text(path):
    with open(path, 'rb') as handle:
        raw = handle.read()
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ExtractionFailed(
            'invalid_encoding', 'Text files must be UTF-8 encoded.'
        )


def _extract_plain(path, file_type):
    text = _read_text(path)
    pages = [{'page': 1, 'text': text}] if text else []
    return {
        'text': text,
        'pages': pages,
        'page_count': 1 if text else 0,
        'extractor': 'native-text',
        'ocr': False,
        'sections': [],
    }


def _docx_blocks(path):
    try:
        from docx import Document
    except ImportError:
        raise ExtractionFailed(
            'extractor_unavailable', 'DOCX extraction is not installed.'
        )
    document = Document(path)
    lines = []
    sections = []
    heading = None
    for paragraph in document.paragraphs:
        text = (paragraph.text or '').strip()
        if not text:
            continue
        style = (paragraph.style.name if paragraph.style else '') or ''
        if style.lower().startswith('heading'):
            heading = text
            sections.append(heading)
        lines.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = [(cell.text or '').strip().replace('\n', ' ') for cell in row.cells]
            if any(cells):
                lines.append(' | '.join(cells))
    text = '\n'.join(lines)
    return text, [{'page': 1, 'text': text}] if text else [], sections


def _extract_docx(path):
    text, pages, sections = _docx_blocks(path)
    return {
        'text': text,
        'pages': pages,
        'page_count': 1 if text else 0,
        'extractor': 'python-docx',
        'ocr': False,
        'sections': sections,
    }


def _extract_pdf_pdfplumber(path, max_pages):
    try:
        import pdfplumber
    except ImportError:
        raise ExtractionFailed(
            'extractor_unavailable', 'PDF extraction is not installed.'
        )
    pages = []
    with pdfplumber.open(path) as pdf:
        total = len(pdf.pages)
        if total > max_pages:
            raise ExtractionFailed(
                'page_limit_exceeded',
                f'The PDF exceeds the {max_pages}-page limit.',
            )
        for page in pdf.pages:
            pages.append(
                {'page': page.page_number, 'text': page.extract_text() or ''}
            )
    text = '\n\n'.join(page['text'] for page in pages).strip()
    return {
        'text': text,
        'pages': pages,
        'page_count': len(pages),
        'extractor': 'pdfplumber',
        'ocr': False,
        'sections': [],
    }


def _extract_pdf_docling(path, max_pages):
    try:
        from docling.document_converter import DocumentConverter
    except ImportError:
        raise ExtractionFailed(
            'extractor_unavailable',
            'Docling is not installed on this server.',
        )
    # Enforce the page bound before conversion; Docling processes the whole
    # document in one call.
    try:
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            total = len(pdf.pages)
    except ImportError:
        total = 0
    if total and total > max_pages:
        raise ExtractionFailed(
            'page_limit_exceeded',
            f'The PDF exceeds the {max_pages}-page limit.',
        )
    converter = DocumentConverter()
    result = converter.convert(path)
    document = result.document
    text = document.export_to_markdown()
    pages = []
    for number, page in enumerate(getattr(document, 'pages', {}) or {}, start=1):
        pages.append({'page': number, 'text': ''})
    if not pages:
        pages = [{'page': 1, 'text': text}]
    return {
        'text': text,
        'pages': pages,
        'page_count': len(pages),
        'extractor': 'docling',
        'ocr': True,
        'sections': [],
    }


def _extract_pdf(path, max_pages, ocr, extractor):
    if extractor == 'docling':
        return _extract_pdf_docling(path, max_pages)
    if extractor == 'pdfplumber':
        return _extract_pdf_pdfplumber(path, max_pages)

    # auto: prefer Docling when installed, but never require it for text PDFs.
    try:
        return _extract_pdf_docling(path, max_pages)
    except ExtractionFailed as error:
        if error.code != 'extractor_unavailable':
            raise
        result = _extract_pdf_pdfplumber(path, max_pages)
        if not result['text'] and ocr:
            raise ExtractionFailed(
                'ocr_unavailable',
                'This PDF has no text layer and Docling OCR is not installed.',
            )
        return result


def run(payload):
    file_type = payload.get('file_type')
    path = payload.get('path')
    max_pages = max(1, int(payload.get('max_pages') or 200))
    ocr = bool(payload.get('ocr'))
    extractor = (payload.get('extractor') or 'auto').lower()

    if file_type == 'pdf':
        result = _extract_pdf(path, max_pages, ocr, extractor)
    elif file_type == 'docx':
        result = _extract_docx(path)
    elif file_type in ('txt', 'markdown'):
        result = _extract_plain(path, file_type)
    else:
        raise ExtractionFailed('unsupported_file_type', 'Unsupported file type.')

    if not (result.get('text') or '').strip():
        raise ExtractionFailed(
            'no_text',
            'No extractable text was found in the document.',
        )
    return result


def main():
    try:
        payload = json.loads(sys.stdin.read() or '{}')
        result = run(payload)
        sys.stdout.write(json.dumps({'ok': True, **result}))
    except ExtractionFailed as error:
        sys.stdout.write(
            json.dumps(
                {'ok': False, 'code': error.code, 'message': error.message}
            )
        )
    except Exception:
        # Parser messages can echo document fragments; never forward them.
        sys.stdout.write(
            json.dumps(
                {
                    'ok': False,
                    'code': 'extraction_failed',
                    'message': 'The document could not be read.',
                }
            )
        )


if __name__ == '__main__':
    main()
