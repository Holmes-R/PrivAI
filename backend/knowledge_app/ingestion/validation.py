"""Upload validation that does not trust filenames or client content types."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass

from django.conf import settings

from ..models import KnowledgeDocument


class InvalidUpload(Exception):
    """A safe, user-presentable upload rejection."""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


EXTENSION_TYPES = {
    'pdf': KnowledgeDocument.FILE_TYPE_PDF,
    'docx': KnowledgeDocument.FILE_TYPE_DOCX,
    'txt': KnowledgeDocument.FILE_TYPE_TXT,
    'md': KnowledgeDocument.FILE_TYPE_MARKDOWN,
    'markdown': KnowledgeDocument.FILE_TYPE_MARKDOWN,
}

FILE_TYPE_EXTENSIONS = {
    KnowledgeDocument.FILE_TYPE_PDF: 'pdf',
    KnowledgeDocument.FILE_TYPE_DOCX: 'docx',
    KnowledgeDocument.FILE_TYPE_TXT: 'txt',
    KnowledgeDocument.FILE_TYPE_MARKDOWN: 'md',
}


@dataclass
class ValidatedUpload:
    file_type: str
    filename: str
    size: int


def _extension(filename):
    return (filename.rsplit('.', 1)[-1] if '.' in filename else '').lower()


def _max_bytes(file_type):
    if file_type == KnowledgeDocument.FILE_TYPE_PDF:
        return settings.DOCUMENT_MAX_BYTES
    if file_type == KnowledgeDocument.FILE_TYPE_DOCX:
        return settings.DOCUMENT_MAX_DOCX_BYTES
    return settings.DOCUMENT_MAX_BYTES


def _read_head(upload, length=65536):
    try:
        upload.seek(0)
    except (AttributeError, OSError):
        pass
    head = upload.read(length)
    try:
        upload.seek(0)
    except (AttributeError, OSError):
        pass
    return head or b''


def _validate_pdf(head):
    if not head.startswith(b'%PDF-'):
        raise InvalidUpload(
            'invalid_file', 'The file is not a valid PDF document.'
        )


def _validate_docx(upload, head):
    if not head.startswith(b'PK\x03\x04'):
        raise InvalidUpload(
            'invalid_file', 'The file is not a valid DOCX document.'
        )
    try:
        upload.seek(0)
        with zipfile.ZipFile(upload) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError):
        raise InvalidUpload(
            'invalid_file', 'The DOCX archive is damaged or unsupported.'
        )
    finally:
        try:
            upload.seek(0)
        except (AttributeError, OSError):
            pass
    if 'word/document.xml' not in names:
        raise InvalidUpload(
            'invalid_file', 'The file is not a valid DOCX document.'
        )


def _validate_text(head):
    if b'\x00' in head:
        raise InvalidUpload(
            'invalid_file', 'The text file contains binary data.'
        )
    try:
        head.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise InvalidUpload(
            'invalid_encoding', 'Text files must be UTF-8 encoded.'
        )


def validate_upload(upload, *, declared_type=None):
    """Validate extension, magic bytes, encoding and size.

    ``declared_type`` is only a cross-check; the extension and file signature
    decide what the file is.
    """
    filename = getattr(upload, 'name', '') or ''
    file_type = EXTENSION_TYPES.get(_extension(filename))
    if file_type is None:
        raise InvalidUpload(
            'unsupported_file_type',
            'Supported formats are PDF, DOCX, TXT and Markdown.',
        )
    if declared_type and declared_type != file_type:
        raise InvalidUpload(
            'file_type_mismatch',
            'The declared file type does not match the uploaded file.',
        )

    size = getattr(upload, 'size', None)
    if size is None:
        try:
            upload.seek(0, 2)
            size = upload.tell()
            upload.seek(0)
        except (AttributeError, OSError):
            size = 0
    if size <= 0:
        raise InvalidUpload('empty_file', 'The uploaded file is empty.')
    limit = _max_bytes(file_type)
    if size > limit:
        raise InvalidUpload(
            'file_too_large',
            f'The file exceeds the {limit // (1024 * 1024)} MiB limit.',
        )

    head = _read_head(upload)
    if file_type == KnowledgeDocument.FILE_TYPE_PDF:
        _validate_pdf(head)
    elif file_type == KnowledgeDocument.FILE_TYPE_DOCX:
        _validate_docx(upload, head)
    else:
        _validate_text(head)

    return ValidatedUpload(
        file_type=file_type,
        filename=filename,
        size=size,
    )
