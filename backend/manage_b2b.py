#!/usr/bin/env python
"""Management entry point for the PrivAI B2B SaaS product.

The legacy application continues to use ``manage.py``. This entry point binds
the new product to ``privai_django.settings_b2b`` so the two can run side by
side on separate databases during migration.
"""
import os
import sys


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'privai_django.settings_b2b')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and available "
            "on your PYTHONPATH environment variable? Did you forget to "
            "activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
