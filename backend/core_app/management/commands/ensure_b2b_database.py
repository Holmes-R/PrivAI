"""Ensure the configured B2B PostgreSQL database exists without touching others."""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        'Create the configured PostgreSQL database when missing. '
        'Existing databases are never modified.'
    )

    def handle(self, *args, **options):
        database = settings.DATABASES['default']
        engine = database.get('ENGINE', '')
        name = database.get('NAME') or ''
        if engine != 'django.db.backends.postgresql':
            self.stdout.write('Database backend is not PostgreSQL; nothing to do.')
            return

        import psycopg
        from psycopg import sql

        user = database.get('USER') or ''
        options_ = database.get('OPTIONS') or {}
        connect_kwargs = {
            'dbname': 'postgres',
            'user': user,
            'password': database.get('PASSWORD') or '',
            'host': database.get('HOST') or '',
            'port': database.get('PORT') or '',
        }
        if options_.get('sslmode'):
            connect_kwargs['sslmode'] = options_['sslmode']
        owner = user or name
        try:
            with psycopg.connect(**connect_kwargs, autocommit=True) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        'SELECT 1 FROM pg_database WHERE datname = %s',
                        [name],
                    )
                    if cursor.fetchone() is not None:
                        self.stdout.write(f'Database {name!r} already exists.')
                        return
                    statement = sql.SQL('CREATE DATABASE {} OWNER {}').format(
                        sql.Identifier(name),
                        sql.Identifier(owner),
                    )
                    cursor.execute(statement)
        except psycopg.errors.DuplicateDatabase:
            self.stdout.write(f'Database {name!r} already exists.')
            return
        except Exception as error:
            raise CommandError(
                f'Could not ensure database {name!r}: {type(error).__name__}'
            ) from error
        self.stdout.write(f'Created database {name!r}.')
