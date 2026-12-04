"""PrivAI Django package.

The legacy application exposes its Celery app as ``privai_django.celery_app``
so ``celery -A privai_django`` keeps working. The import is lazy: the B2B
product uses PostgreSQL-backed jobs and must not require Celery (or Redis) just
to load its settings.
"""

__all__ = ["celery_app"]


def __getattr__(name):
    if name == "celery_app":
        from .celery import app

        return app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
