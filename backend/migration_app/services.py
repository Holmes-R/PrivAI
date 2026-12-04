"""Pure helpers for the legacy import.

Kept free of database access so they can be unit-tested without fixtures.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone as dt_timezone

from django.utils import timezone
from django.utils.text import slugify

from legacy_import.files import (  # re-exported for callers/tests
    resolve_media_path,
    sha256_file,
    sha256_stream,
)

__all__ = [
    'ROLE_MAP',
    'FILE_TYPE_MAP',
    'build_destination_name',
    'build_org_slug',
    'map_file_type',
    'map_role',
    'parse_json',
    'resolve_media_path',
    'sha256_file',
    'sha256_stream',
    'to_bool',
    'to_datetime',
    'to_int',
]

# Legacy roles were viewer/editor/owner. The new product has no read-only role,
# so viewer maps to the least-privileged role (support_agent). Editor managed
# documents but not members, which is closest to knowledge_manager. Only owner
# maps to owner: ownership is never invented.
ROLE_MAP = {
    'owner': 'owner',
    'editor': 'knowledge_manager',
    'viewer': 'support_agent',
}

# gdoc/notion were remote-only records; they become articles and are marked for
# re-upload because no original file exists locally.
FILE_TYPE_MAP = {
    'pdf': 'pdf',
    'docx': 'docx',
    'txt': 'txt',
    'md': 'markdown',
    'markdown': 'markdown',
    'gdoc': 'article',
    'notion': 'article',
}


def map_role(legacy_role):
    """Return the new role for a legacy role, or ``None`` when unknown."""
    if not legacy_role:
        return None
    return ROLE_MAP.get(str(legacy_role).strip().lower())


def map_file_type(legacy_file_type):
    """Return the new file type for a legacy type, or ``None`` when unknown."""
    if not legacy_file_type:
        return None
    return FILE_TYPE_MAP.get(str(legacy_file_type).strip().lower())


def build_org_slug(workspace_id, name, max_length=60):
    """Deterministic, collision-resistant slug for a legacy workspace.

    The workspace id is part of the slug so retries generate the same value.
    An existing slug without a mapping row is reported as a conflict rather
    than adopted, because adopting could merge two unrelated tenants.
    """
    suffix = f'-ws{workspace_id}'
    budget = max(1, max_length - len(suffix))
    base = slugify(name or '')[:budget].strip('-') or 'workspace'
    return f'{base}{suffix}'[:max_length]


def build_destination_name(document_id, revision, original_name, max_length=240):
    """Build a bounded, filesystem-safe storage name for an original."""
    name = os.path.basename(original_name or '') or 'original'
    name = re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('._') or 'original'
    name = name[:120]
    candidate = f'knowledge/{document_id}/r{int(revision or 1)}/{name}'
    return candidate[:max_length]


def to_datetime(value):
    """Coerce a raw SQL value into an aware datetime, or return ``None``.

    SQLite can return datetimes as strings, so both forms are accepted.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith('Z'):
            text = text[:-1] + '+00:00'
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M:%S.%f'):
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
            else:
                return None
    else:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, dt_timezone.utc)
    return parsed


def to_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {'1', 'true', 't', 'yes', 'y', 'on'}
    return False


def to_int(value, default=None):
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_json(value, default_factory=list):
    """Parse a JSON column that may arrive as text, bytes, list or dict."""
    if value is None:
        return default_factory()
    if isinstance(value, (list, dict)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode('utf-8', 'replace')
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default_factory()
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return default_factory()
        return parsed
    return default_factory()
