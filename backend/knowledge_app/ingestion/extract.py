"""Run document extraction, normally in a bounded subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from . import extract_worker


class ExtractionError(Exception):
    """A safe extraction failure suitable for storage and display."""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class ExtractionResult:
    text: str
    pages: list[dict] = field(default_factory=list)
    page_count: int = 0
    extractor: str = 'unknown'
    ocr: bool = False
    sections: list[str] = field(default_factory=list)


def _backend_root():
    # .../backend/knowledge_app/ingestion/extract.py -> .../backend
    return str(Path(__file__).resolve().parents[2])


def _run_subprocess(path, file_type):
    payload = {
        'path': path,
        'file_type': file_type,
        'max_pages': settings.DOCUMENT_MAX_PDF_PAGES,
        'ocr': settings.INGESTION_OCR_ENABLED,
        'extractor': settings.PDF_EXTRACTOR,
    }
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join(
        item for item in (env.get('PYTHONPATH', ''), _backend_root()) if item
    )
    timeout = settings.INGESTION_SUBPROCESS_TIMEOUT_SECONDS
    try:
        completed = subprocess.run(
            [sys.executable, '-m', 'knowledge_app.ingestion.extract_worker'],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            cwd=_backend_root(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ExtractionError(
            'extraction_timeout',
            'Document processing timed out. The file may be too complex.',
        )
    except OSError:
        raise ExtractionError(
            'extractor_unavailable', 'Document extraction could not start.'
        )
    output = (completed.stdout or '').strip()
    try:
        result = json.loads(output) if output else {}
    except json.JSONDecodeError:
        raise ExtractionError(
            'extraction_failed', 'The document could not be read.'
        )
    if not result.get('ok'):
        raise ExtractionError(
            result.get('code') or 'extraction_failed',
            result.get('message') or 'The document could not be read.',
        )
    return result


def _run_inline(path, file_type):
    payload = {
        'path': path,
        'file_type': file_type,
        'max_pages': settings.DOCUMENT_MAX_PDF_PAGES,
        'ocr': settings.INGESTION_OCR_ENABLED,
        'extractor': settings.PDF_EXTRACTOR,
    }
    try:
        result = extract_worker.run(payload)
    except extract_worker.ExtractionFailed as error:
        raise ExtractionError(error.code, error.message)
    return {'ok': True, **result}


def extract_file(path, file_type):
    if settings.INGESTION_SUBPROCESS:
        result = _run_subprocess(path, file_type)
    else:
        result = _run_inline(path, file_type)

    text = result.get('text') or ''
    max_chars = settings.INGESTION_MAX_EXTRACTED_CHARS
    if len(text) > max_chars:
        raise ExtractionError(
            'text_too_large',
            'The extracted text exceeds the processing limit.',
        )
    pages = result.get('pages') or []
    if len(pages) > settings.DOCUMENT_MAX_PDF_PAGES:
        raise ExtractionError(
            'page_limit_exceeded',
            f'The document exceeds the {settings.DOCUMENT_MAX_PDF_PAGES}-page limit.',
        )
    return ExtractionResult(
        text=text,
        pages=pages,
        page_count=int(result.get('page_count') or len(pages)),
        extractor=result.get('extractor') or 'unknown',
        ocr=bool(result.get('ocr')),
        sections=list(result.get('sections') or []),
    )
