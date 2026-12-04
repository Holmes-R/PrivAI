"""Read-only inventory of the legacy PrivAI database.

This command never writes to the legacy database and never prints private
content (no emails, titles, document text or file hashes). It reports counts,
distributions, integrity anomalies and file-presence/hash-match results so a
migration rehearsal can be planned and reconciled.

Usage::

    DJANGO_SETTINGS_MODULE=privai_django.settings_b2b \
        python manage.py inventory_legacy --json /tmp/legacy-inventory.json

Exit codes: 0 success, 1 configuration/database error, 2 strict violation.
"""

import json
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction
from django.db.utils import DatabaseError

from legacy_import.files import (  # re-exported for tests
    resolve_media_path,
    sha256_file,
)
from legacy_import.tables import LEGACY_TABLES, REQUIRED_TABLES


class Command(BaseCommand):
    help = 'Produce a read-only inventory of the legacy PrivAI database.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--database',
            default=getattr(settings, 'LEGACY_DATABASE_ALIAS', 'default'),
            help='Database alias holding the legacy tables.',
        )
        parser.add_argument(
            '--media-root',
            default=getattr(settings, 'LEGACY_MEDIA_ROOT', settings.MEDIA_ROOT),
            help='Filesystem root of legacy original files.',
        )
        parser.add_argument(
            '--json',
            dest='json_path',
            default=None,
            help='Write the full JSON report to this path.',
        )
        parser.add_argument(
            '--max-files',
            type=int,
            default=500,
            help='Maximum original files to verify (0 means all).',
        )
        parser.add_argument(
            '--no-verify-files',
            action='store_true',
            help='Skip original-file presence and hash checks.',
        )
        parser.add_argument(
            '--scan-orphan-files',
            action='store_true',
            help='Walk the media root and report files with no document row.',
        )
        parser.add_argument(
            '--baseline',
            default=None,
            help='Compare against a previous JSON report (drift detection).',
        )
        parser.add_argument(
            '--strict',
            action='store_true',
            help='Exit 2 when anomalies are found.',
        )

    # -- helpers ------------------------------------------------------------

    def _table_exists(self, cursor, vendor, table):
        if vendor == 'postgresql':
            cursor.execute(
                'SELECT 1 FROM information_schema.tables '
                "WHERE table_name = %s AND table_schema NOT IN "
                "('pg_catalog', 'information_schema')",
                [table],
            )
        elif vendor == 'sqlite':
            cursor.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = %s",
                [table],
            )
        else:
            return False
        return cursor.fetchone() is not None

    def _count(self, cursor, quote, table, where=''):
        cursor.execute(f'SELECT COUNT(*) FROM {quote(table)} {where}')
        return cursor.fetchone()[0]

    def _group_counts(self, cursor, quote, table, column):
        cursor.execute(
            f'SELECT {quote(column)}, COUNT(*) FROM {quote(table)} '
            f'GROUP BY {quote(column)} ORDER BY 2 DESC'
        )
        return {
            (str(row[0]) if row[0] is not None else 'null'): row[1]
            for row in cursor.fetchall()
        }

    # -- main ---------------------------------------------------------------

    def handle(self, *args, **options):
        alias = options['database']
        if alias not in connections:
            raise CommandError(f'Unknown database alias: {alias}')

        connection = connections[alias]
        vendor = connection.vendor
        quote = connection.ops.quote_name

        try:
            connection.ensure_connection()
        except DatabaseError as exc:
            raise CommandError(f'Cannot connect to {alias}: {exc}') from exc

        report = {
            'generated_at': datetime.now(dt_timezone.utc).isoformat(),
            'database_alias': alias,
            'vendor': vendor,
            'tables': {'present': [], 'missing': []},
            'counts': {},
            'distributions': {},
            'integrity': {},
            'files': {},
            'warnings': [],
            'errors': [],
        }

        # Enforce read-only at the database session level where supported.
        read_only_enforced = False
        try:
            if vendor == 'postgresql':
                with connection.cursor() as cursor:
                    cursor.execute(
                        'SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY'
                    )
                read_only_enforced = True
        except DatabaseError:
            report['warnings'].append('read_only_not_enforced')

        try:
            with transaction.atomic(using=alias):
                with connection.cursor() as cursor:
                    present = {}
                    for name, table in LEGACY_TABLES.items():
                        exists = self._table_exists(cursor, vendor, table)
                        present[name] = exists
                        bucket = 'present' if exists else 'missing'
                        report['tables'][bucket].append(name)

                    for name in REQUIRED_TABLES:
                        if not present.get(name):
                            report['errors'].append(f'required_table_missing:{name}')

                    for name, table in LEGACY_TABLES.items():
                        if present[name]:
                            report['counts'][name] = self._count(
                                cursor, quote, table
                            )

                    self._distributions(cursor, quote, present, report)
                    self._integrity(cursor, quote, present, report)

                if not options['no_verify_files'] and present.get('documents'):
                    with connection.cursor() as cursor:
                        self._verify_files(
                            cursor, quote, report, options
                        )
        finally:
            if read_only_enforced:
                try:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            'SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE'
                        )
                except DatabaseError:
                    pass

        report['read_only_enforced'] = read_only_enforced

        if options['baseline']:
            self._compare_baseline(report, options['baseline'])

        strict_failure = bool(
            report['errors']
            or report['files'].get('missing')
            or report['files'].get('hash_mismatch')
        )
        report['strict_failure'] = strict_failure

        self._print_summary(report)

        if options['json_path']:
            self._write_json(report, options['json_path'])

        if report['errors'] and any(
            e.startswith('required_table_missing') for e in report['errors']
        ):
            raise CommandError('Legacy schema incomplete; see report.errors.')
        if options['strict'] and strict_failure:
            # Exit code 2 is distinct from configuration errors (1) so CI can
            # tell "schema unreadable" from "inventory found drift".
            raise SystemExit(2)

    # -- sections -----------------------------------------------------------

    def _distributions(self, cursor, quote, present, report):
        dist = report['distributions']

        if present.get('documents'):
            dist['documents_by_status'] = self._group_counts(
                cursor, quote, LEGACY_TABLES['documents'], 'ingestion_status'
            )
            dist['documents_by_file_type'] = self._group_counts(
                cursor, quote, LEGACY_TABLES['documents'], 'file_type'
            )
            documents = quote(LEGACY_TABLES['documents'])
            cursor.execute(
                f'SELECT COUNT(*) FROM {documents} WHERE active_revision IS NULL'
            )
            dist['documents_never_published'] = cursor.fetchone()[0]
            cursor.execute(
                f'SELECT COUNT(*) FROM {documents} '
                f'WHERE active_revision IS NOT NULL AND active_revision <> revision'
            )
            dist['documents_pending_replacement'] = cursor.fetchone()[0]

        if present.get('workspaces'):
            dist['workspaces_by_kind'] = self._group_counts(
                cursor, quote, LEGACY_TABLES['workspaces'], 'is_personal'
            )

        if present.get('memberships'):
            dist['memberships_by_role'] = self._group_counts(
                cursor, quote, LEGACY_TABLES['memberships'], 'role'
            )

        if present.get('invitations'):
            invitations = quote(LEGACY_TABLES['invitations'])
            cursor.execute(
                f'SELECT COUNT(*) FROM {invitations} WHERE accepted_at IS NULL'
            )
            dist['invitations_open'] = cursor.fetchone()[0]
            now_expr = (
                'NOW()'
                if cursor.db.vendor == 'postgresql'
                else "datetime('now')"
            )
            cursor.execute(
                f'SELECT COUNT(*) FROM {invitations} '
                f'WHERE accepted_at IS NULL AND expires_at < {now_expr}'
            )
            dist['invitations_expired_open'] = cursor.fetchone()[0]

        if present.get('quality_reports'):
            reports = quote(LEGACY_TABLES['quality_reports'])
            cursor.execute(f'SELECT COUNT(*) FROM {reports} WHERE resolved = 0')
            dist['quality_reports_unresolved'] = cursor.fetchone()[0]

    def _integrity(self, cursor, quote, present, report):
        integrity = report['integrity']

        def scalar(sql):
            cursor.execute(sql)
            return cursor.fetchone()[0]

        if present.get('documents') and present.get('workspaces'):
            documents = quote(LEGACY_TABLES['documents'])
            workspaces = quote(LEGACY_TABLES['workspaces'])
            integrity['documents_without_workspace'] = scalar(
                f'SELECT COUNT(*) FROM {documents} d '
                f'LEFT JOIN {workspaces} w ON d.workspace_id = w.id '
                f'WHERE w.id IS NULL'
            )
        if present.get('documents'):
            documents = quote(LEGACY_TABLES['documents'])
            integrity['documents_without_file'] = scalar(
                f"SELECT COUNT(*) FROM {documents} "
                f"WHERE file IS NULL OR file = ''"
            )
        if present.get('documents') and present.get('users'):
            documents = quote(LEGACY_TABLES['documents'])
            users = quote(LEGACY_TABLES['users'])
            integrity['documents_without_user'] = scalar(
                f'SELECT COUNT(*) FROM {documents} d '
                f'LEFT JOIN {users} u ON d.user_id = u.id '
                f'WHERE u.id IS NULL'
            )
        if present.get('memberships') and present.get('users'):
            memberships = quote(LEGACY_TABLES['memberships'])
            users = quote(LEGACY_TABLES['users'])
            integrity['memberships_without_user'] = scalar(
                f'SELECT COUNT(*) FROM {memberships} m '
                f'LEFT JOIN {users} u ON m.user_id = u.id '
                f'WHERE u.id IS NULL'
            )

    def _verify_files(self, cursor, quote, report, options):
        media_root = options['media_root']
        max_files = options['max_files']
        documents = quote(LEGACY_TABLES['documents'])

        limit_clause = '' if not max_files else f'LIMIT {int(max_files) + 1}'
        cursor.execute(
            f'SELECT id, file, content_hash FROM {documents} '
            f"WHERE file IS NOT NULL AND file <> '' "
            f'ORDER BY id {limit_clause}'
        )
        rows = cursor.fetchall()
        truncated = bool(max_files and len(rows) > max_files)
        if truncated:
            rows = rows[:max_files]

        result = {
            'checked': 0,
            'present': 0,
            'missing': 0,
            'hash_match': 0,
            'hash_mismatch': 0,
            'outside_media_root': 0,
            'unreadable': 0,
            'media_root': str(media_root),
            'truncated': truncated,
            'missing_sample': [],
            'mismatch_sample': [],
        }

        referenced = set()
        for doc_id, stored_path, stored_hash in rows:
            result['checked'] += 1
            resolved = resolve_media_path(media_root, stored_path)
            if resolved is None:
                result['outside_media_root'] += 1
                continue
            referenced.add(str(resolved))
            if not resolved.exists():
                result['missing'] += 1
                if len(result['missing_sample']) < 10:
                    result['missing_sample'].append(str(doc_id))
                continue
            result['present'] += 1
            if stored_hash:
                try:
                    actual = sha256_file(resolved)
                except OSError:
                    result['unreadable'] += 1
                    continue
                if actual == stored_hash:
                    result['hash_match'] += 1
                else:
                    result['hash_mismatch'] += 1
                    if len(result['mismatch_sample']) < 10:
                        result['mismatch_sample'].append(str(doc_id))

        if options['scan_orphan_files']:
            result['orphan_files'] = self._scan_orphans(media_root, referenced)

        report['files'] = result

    def _scan_orphans(self, media_root, referenced):
        root = Path(media_root)
        if not root.exists():
            return {'scanned': 0, 'orphans': 0}
        scanned = 0
        orphans = 0
        for path in root.rglob('*'):
            if not path.is_file():
                continue
            scanned += 1
            if str(path.resolve()) not in referenced:
                orphans += 1
        return {'scanned': scanned, 'orphans': orphans}

    def _compare_baseline(self, report, baseline_path):
        try:
            with open(baseline_path, encoding='utf-8') as handle:
                baseline = json.load(handle)
        except (OSError, ValueError) as exc:
            report['warnings'].append(f'baseline_unreadable:{exc.__class__.__name__}')
            return

        deltas = {}
        for key, value in report['counts'].items():
            previous = baseline.get('counts', {}).get(key)
            if previous is not None and previous != value:
                deltas[key] = {'previous': previous, 'current': value}
        report['baseline_deltas'] = deltas
        if deltas:
            report['warnings'].append('baseline_drift')

    # -- output -------------------------------------------------------------

    def _print_summary(self, report):
        self.stdout.write('Legacy inventory (read-only)')
        self.stdout.write(f"  database: {report['database_alias']} ({report['vendor']})")
        self.stdout.write(
            f"  read-only enforced: {report.get('read_only_enforced')}"
        )
        for name in sorted(report['counts']):
            self.stdout.write(f"  {name}: {report['counts'][name]}")
        if report['tables']['missing']:
            self.stdout.write(
                f"  missing tables: {', '.join(report['tables']['missing'])}"
            )
        files = report.get('files') or {}
        if files:
            self.stdout.write(
                '  files: checked={checked} present={present} missing={missing} '
                'hash_match={hash_match} hash_mismatch={hash_mismatch}'.format(
                    **files
                )
            )
        for warning in report['warnings']:
            self.stdout.write(f'  warning: {warning}')
        for error in report['errors']:
            self.stdout.write(f'  error: {error}')

    def _write_json(self, report, path):
        target = Path(path)
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, 'w', encoding='utf-8') as handle:
            json.dump(report, handle, indent=2, sort_keys=True)
        self.stdout.write(f'  report: {target}')
