"""Cache keys for generated summaries and suggestions.

A result is only valid for the same revision, the same effective provider and
privacy policy, and the same relevant model/input configuration. Callers must
authorize the document before looking up a key.
"""

from __future__ import annotations

import hashlib
import json

from django.conf import settings
from django.core.cache import cache

CACHE_SCHEMA = "v1"


def provider_fingerprint(mode: str) -> dict:
    if mode == "cloud":
        return {
            "mode": "cloud",
            "allowed": bool(settings.ALLOW_CLOUD_GENERATION),
            "model": settings.GEMINI_MODEL,
            "configured": bool(settings.GEMINI_API_KEY),
        }
    return {
        "mode": "local",
        "model": settings.LOCAL_GENERATION_MODEL,
    }


def generation_key(*, user_id, action, mode, revisions, extra=None):
    payload = {
        "schema": CACHE_SCHEMA,
        "user": user_id,
        "action": action,
        "provider": provider_fingerprint(mode),
        "revisions": sorted(revisions),
        "extra": extra or {},
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"privai:generation:{digest}"


def get_generation(key):
    return cache.get(key)


def set_generation(key, value):
    cache.set(key, value, settings.GENERATION_CACHE_SECONDS)
