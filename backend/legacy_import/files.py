"""Filesystem helpers shared by legacy inventory and migration tooling."""

import hashlib
from pathlib import Path


def sha256_stream(fileobj, chunk_size=1024 * 1024):
    """Hash an open binary stream."""
    digest = hashlib.sha256()
    for block in iter(lambda: fileobj.read(chunk_size), b''):
        if isinstance(block, str):
            block = block.encode('utf-8')
        digest.update(block)
    return digest.hexdigest()


def sha256_file(path, chunk_size=1024 * 1024):
    with open(path, 'rb') as handle:
        return sha256_stream(handle, chunk_size=chunk_size)


def resolve_media_path(root, relative):
    """Resolve a stored path under ``root``, refusing traversal and symlinks.

    Returns ``None`` when the path escapes the media root.
    """
    if not relative:
        return None
    root_path = Path(root).resolve()
    candidate = Path(relative)
    if not candidate.is_absolute():
        candidate = root_path / candidate
    candidate = candidate.resolve()
    try:
        candidate.relative_to(root_path)
    except ValueError:
        return None
    return candidate
