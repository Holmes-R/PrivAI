"""Private original-file storage helpers.

Files are stored through Django's configured storage (local media in
development, S3-compatible in production). Long reads and writes happen outside
database transactions and are size-bounded while streaming.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from contextlib import contextmanager

from django.conf import settings
from django.core.files.storage import default_storage
from django.utils.text import get_valid_filename


class StorageError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def save_original(upload, organization_id, document_id, revision, filename):
    safe_name = get_valid_filename(os.path.basename(filename or 'original'))
    path = (
        f'knowledge/{organization_id}/{document_id}/'
        f'r{revision}/{safe_name}'
    )
    try:
        return default_storage.save(path, upload)
    except OSError:
        raise StorageError(
            'storage_unavailable', 'The original file could not be stored.'
        )


def delete_original(name):
    if not name:
        return
    try:
        if default_storage.exists(name):
            default_storage.delete(name)
    except OSError:
        # Cleanup is retried by the job queue; a missing file is success.
        raise StorageError(
            'storage_unavailable', 'The original file could not be removed.'
        )


def hash_original(name):
    digest = hashlib.sha256()
    size = 0
    try:
        with default_storage.open(name, 'rb') as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b''):
                size += len(block)
                if size > settings.DOCUMENT_MAX_DOCX_BYTES:
                    raise StorageError(
                        'file_too_large', 'The stored file exceeds the limit.'
                    )
                digest.update(block)
    except FileNotFoundError:
        raise StorageError(
            'original_missing', 'The original file is missing.'
        )
    except OSError:
        raise StorageError(
            'storage_unavailable', 'The original file could not be read.'
        )
    return digest.hexdigest(), size


@contextmanager
def materialize_original(name):
    """Yield a local temporary path for a stored original, then remove it."""
    handle = tempfile.NamedTemporaryFile(
        prefix='privai-ingest-', suffix='.bin', delete=False
    )
    path = handle.name
    handle.close()
    size = 0
    try:
        with default_storage.open(name, 'rb') as source, open(path, 'wb') as target:
            for block in iter(lambda: source.read(1024 * 1024), b''):
                size += len(block)
                if size > settings.DOCUMENT_MAX_DOCX_BYTES:
                    raise StorageError(
                        'file_too_large', 'The stored file exceeds the limit.'
                    )
                target.write(block)
        yield path
    except FileNotFoundError:
        raise StorageError(
            'original_missing', 'The original file is missing.'
        )
    except OSError:
        raise StorageError(
            'storage_unavailable', 'The original file could not be read.'
        )
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
