"""Import the legacy PrivAI database into the B2B product.

Safety model
------------
- Reads the legacy database through a static table map; on PostgreSQL the
  session is read-only unless the legacy alias is the same database as the
  target (apply mode only).
- Defaults to a dry run. Nothing is written unless ``--apply`` is passed.
- Writes are retry-safe: every created record gets an explicit row in
  ``LegacyRecordMap`` (and documents also get a natural ``legacy_source_id``),
  so a re-run skips what already exists instead of duplicating it.
- Never invents ownership or approval. Imported documents are drafts with
  ``internal_only`` classification; only legacy owner memberships map to the
  owner role. Organizations without an owner are deactivated.
- Files are copied outside database transactions. Missing originals are
  preserved as metadata with ``requires_reupload=True``.
- Legacy conversations and quality reports are archived with
  ``citation_status='unverified'`` and never used for retrieval.
"""

from __future__ import annotations

import json
import os
import uuid
from collections import Counter
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction
from django.db.models import Count, Q
from django.db.utils import DatabaseError, IntegrityError
from django.utils import timezone

from core_app.models import Membership, Organization, User
from jobs_app.models import Job
from knowledge_app.models import DocumentRevision, KnowledgeDocument
from migration_app.models import (
    LegacyConversation,
    LegacyQualityReport,
    LegacyRecordMap,
    MigrationRun,
)
from migration_app.services import (
    build_destination_name,
    build_org_slug,
    map_file_type,
    map_role,
    parse_json,
    resolve_media_path,
    sha256_file,
    sha256_stream,
    to_bool,
    to_datetime,
    to_int,
)
from legacy_import.tables import LEGACY_TABLES, REQUIRED_TABLES

USER_COLUMNS = (
    'id', 'email', 'first_name', 'last_name', 'password',
    'is_active', 'is_staff', 'is_superuser', 'date_joined',
)
WORKSPACE_COLUMNS = ('id', 'name', 'owner_id', 'is_personal', 'created_at')
MEMBERSHIP_COLUMNS = ('id', 'workspace_id', 'user_id', 'role')
DOCUMENT_COLUMNS = (
    'id', 'user_id', 'workspace_id', 'title', 'file', 'file_type',
    'remote_id', 'remote_url', 'created_at', 'revision', 'content_hash',
    'ingestion_status', 'active_revision', 'chunk_count', 'failure_reason',
)
TEXT_COLUMNS = ('id', 'document_id', 'revision', 'text', 'word_count')
CHAT_COLUMNS = (
    'id', 'user_id', 'document_id', 'question', 'answer', 'sources',
    'created_at',
)
GLOBAL_COLUMNS = ('id', 'user_id', 'question', 'sources', 'created_at')
REPORT_COLUMNS = (
    'id', 'document_id', 'global_question_id', 'history_id', 'revision',
    'chunk_id', 'reason', 'resolved', 'created_at',
)


class Command(BaseCommand):
    help = 'Import the legacy PrivAI database (dry run by default).'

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
            '--apply',
            action='store_true',
            help='Write to the new database. Without this flag the run is a dry run.',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Explicitly force a read-only rehearsal (overrides --apply).',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=0,
            help='Maximum rows per legacy table (0 means all). Useful for rehearsal.',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=200,
            help='Rows fetched per page from the legacy database.',
        )
        parser.add_argument(
            '--no-copy-files',
            action='store_true',
            help='Do not copy originals; imported documents require re-upload.',
        )
        parser.add_argument(
            '--no-verify-copies',
            action='store_true',
            help='Skip hashing copied files (faster, less reconciliation evidence).',
        )
        parser.add_argument(
            '--no-enqueue',
            action='store_true',
            help='Do not queue ingestion jobs for imported documents.',
        )
        parser.add_argument(
            '--adopt-existing-users',
            action='store_true',
            help='Link a legacy user to an existing new account with the same email.',
        )
        parser.add_argument(
            '--require-email-verification',
            action='store_true',
            help='Import active legacy users as unverified instead of preserving login.',
        )
        parser.add_argument(
            '--baseline',
            default=None,
            help='Compare against a previous inventory JSON report.',
        )
        parser.add_argument(
            '--strict',
            action='store_true',
            help='Exit 2 when conflicts, missing files or drift are detected.',
        )

    # -- lifecycle ----------------------------------------------------------

    def handle(self, *args, **options):
        self.options = options
        self.alias = options['database']
        self.apply = bool(options['apply']) and not bool(options['dry_run'])
        self.media_root = options['media_root']
        self.batch_size = max(1, int(options['batch_size']))
        self.limit = max(0, int(options['limit']))
        self.copy_files = not options['no_copy_files']
        self.verify_copies = not options['no_verify_copies']
        self.enqueue = not options['no_enqueue']
        self.adopt_existing_users = bool(options['adopt_existing_users'])
        self.require_email_verification = bool(options['require_email_verification'])
        self.json_path = options['json_path']

        self._cache = {}
        self._column_cache = {}
        self._doc_workspace = {}
        self._chat_user = {}
        self._global_user = {}
        self._run = None
        self._read_only_enforced = False

        self.report = {
            'generated_at': datetime.now(dt_timezone.utc).isoformat(),
            'mode': MigrationRun.MODE_APPLY if self.apply else MigrationRun.MODE_DRY_RUN,
            'source_alias': self.alias,
            'vendor': None,
            'read_only_enforced': False,
            'run_id': None,
            'counts': {},
            'files': Counter(),
            'source_counts_before': {},
            'source_counts_after': {},
            'drift': {},
            'reconciliation': {},
            'conflicts': [],
            'warnings': [],
            'errors': [],
        }

        if self.alias not in connections:
            raise CommandError(f'Unknown database alias: {self.alias}')
        self.connection = connections[self.alias]
        self.vendor = self.connection.vendor
        self.report['vendor'] = self.vendor
        self.quote = self.connection.ops.quote_name

        try:
            self.connection.ensure_connection()
        except DatabaseError as exc:
            raise CommandError(
                f'Cannot connect to {self.alias}: {exc.__class__.__name__}'
            ) from exc

        try:
            self._enforce_read_only()
            self._run_import()
        except Exception as exc:
            self._mark_failed(exc)
            raise
        finally:
            self._restore_read_only()
            self._finish_report()
            self._write_report()

    def _run_import(self):
        self._assert_required_tables()
        self.report['source_counts_before'] = self._source_counts()

        if self.apply:
            self._run = MigrationRun.objects.create(
                mode=MigrationRun.MODE_APPLY,
                status=MigrationRun.STATUS_RUNNING,
                source_alias=self.alias,
            )
            self.report['run_id'] = str(self._run.id)

        self._migrate_users()
        self._migrate_workspaces()
        self._migrate_memberships()
        self._migrate_documents()
        self._migrate_conversations()
        self._migrate_quality_reports()
        self._post_checks()

        self.report['source_counts_after'] = self._source_counts()
        self.report['drift'] = self._drift()

        if self._run:
            self._run.status = MigrationRun.STATUS_COMPLETED
            self._run.finished_at = timezone.now()
            self._run.counts = self.report['counts']
            self._run.report = self._serializable_report()
            self._run.save(
                update_fields=['status', 'finished_at', 'counts', 'report']
            )

        if self.options['strict'] and self._strict_failure():
            raise SystemExit(2)

    # -- database helpers ---------------------------------------------------

    def _table_exists(self, table):
        if self.vendor == 'postgresql':
            sql = (
                'SELECT 1 FROM information_schema.tables '
                'WHERE table_name = %s AND table_schema = ANY '
                '(current_schemas(false))'
            )
            params = [table]
        elif self.vendor == 'sqlite':
            sql = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = %s"
            params = [table]
        else:
            return False
        with self.connection.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchone() is not None

    def _columns(self, table):
        if table in self._column_cache:
            return self._column_cache[table]
        if self.vendor == 'postgresql':
            sql = (
                'SELECT column_name FROM information_schema.columns '
                'WHERE table_name = %s AND table_schema = ANY '
                '(current_schemas(false))'
            )
            params = [table]
        elif self.vendor == 'sqlite':
            sql = f'PRAGMA table_info({self.quote(table)})'
            params = []
        else:
            self._column_cache[table] = set()
            return self._column_cache[table]
        with self.connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()
        if self.vendor == 'sqlite':
            columns = {row[1] for row in rows}
        else:
            columns = {row[0] for row in rows}
        self._column_cache[table] = columns
        return columns

    def _fetch(self, table, columns, after_id, limit):
        available = self._columns(table)
        if not available:
            return []
        selected = [column for column in columns if column in available]
        if 'id' not in selected:
            return []
        projection = ', '.join(self.quote(column) for column in selected)
        sql = (
            f'SELECT {projection} FROM {self.quote(table)} '
            f'WHERE {self.quote("id")} > %s '
            f'ORDER BY {self.quote("id")} LIMIT %s'
        )
        with self.connection.cursor() as cursor:
            cursor.execute(sql, [after_id, limit])
            raw = cursor.fetchall()
        return [
            {column: record.get(column) for column in columns}
            for record in (dict(zip(selected, row)) for row in raw)
        ]

    def _iter_rows(self, table, columns):
        after_id = 0
        yielded = 0
        while True:
            page_size = self.batch_size
            if self.limit:
                remaining = self.limit - yielded
                if remaining <= 0:
                    return
                page_size = min(page_size, remaining)
            rows = self._fetch(table, columns, after_id, page_size)
            if not rows:
                return
            for row in rows:
                yield row
                yielded += 1
            after_id = rows[-1]['id']
            if len(rows) < page_size:
                return

    def _count(self, table):
        with self.connection.cursor() as cursor:
            cursor.execute(f'SELECT COUNT(*) FROM {self.quote(table)}')
            return cursor.fetchone()[0]

    def _source_counts(self):
        counts = {}
        for name, table in LEGACY_TABLES.items():
            if self._table_exists(table):
                counts[name] = self._count(table)
        return counts

    def _drift(self):
        before = self.report['source_counts_before']
        after = self.report['source_counts_after']
        drift = {}
        for name, value in before.items():
            if after.get(name) != value:
                drift[name] = {'before': value, 'after': after.get(name)}
        return drift

    def _enforce_read_only(self):
        enforce = (not self.apply) or self.alias != 'default'
        if not enforce:
            self.report['warnings'].append('read_only_not_enforced_same_database')
            return
        if self.vendor != 'postgresql':
            return
        try:
            with self.connection.cursor() as cursor:
                cursor.execute(
                    'SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY'
                )
            self._read_only_enforced = True
            self.report['read_only_enforced'] = True
        except DatabaseError:
            self.report['warnings'].append('read_only_not_enforced')

    def _restore_read_only(self):
        if not self._read_only_enforced:
            return
        try:
            with self.connection.cursor() as cursor:
                cursor.execute(
                    'SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE'
                )
        except DatabaseError:
            pass
        self._read_only_enforced = False

    # -- mapping ------------------------------------------------------------

    def _remember(self, entity, legacy_id, new_id):
        self._cache[(entity, str(legacy_id))] = new_id

    def _lookup(self, entity, legacy_id):
        if legacy_id is None:
            return None
        key = (entity, str(legacy_id))
        if key in self._cache:
            return self._cache[key]
        if self.apply:
            row = (
                LegacyRecordMap.objects.filter(
                    source_alias=self.alias,
                    entity_type=entity,
                    legacy_id=str(legacy_id),
                )
                .only('new_id')
                .first()
            )
            if row and row.new_id:
                self._cache[key] = row.new_id
                return row.new_id
        return None

    def _store(self, entity, legacy_id, new_id, checksum=''):
        self._remember(entity, legacy_id, new_id)
        if not self.apply:
            return
        LegacyRecordMap.objects.update_or_create(
            source_alias=self.alias,
            entity_type=entity,
            legacy_id=str(legacy_id),
            defaults={'new_id': new_id, 'checksum': checksum or ''},
        )

    # -- reporting ----------------------------------------------------------

    def _bump(self, entity, key, amount=1):
        bucket = self.report['counts'].setdefault(entity, {})
        bucket[key] = bucket.get(key, 0) + amount

    def _conflict(self, entity, legacy_id, reason):
        self._bump(f'{entity}s', 'conflict')
        if len(self.report['conflicts']) < 200:
            self.report['conflicts'].append(
                {'entity': entity, 'legacy_id': str(legacy_id), 'reason': reason}
            )

    def _fail_row(self, entity, legacy_id, exc):
        self._bump(f'{entity}s', 'failed')
        if len(self.report['errors']) < 200:
            self.report['errors'].append(
                {
                    'entity': entity,
                    'legacy_id': str(legacy_id),
                    'error': exc.__class__.__name__,
                }
            )

    def _serializable_report(self):
        report = dict(self.report)
        report['files'] = dict(self.report['files'])
        return report

    def _mark_failed(self, exc):
        if self._run:
            try:
                self._run.status = MigrationRun.STATUS_FAILED
                self._run.finished_at = timezone.now()
                self._run.error_message = exc.__class__.__name__
                self._run.report = self._serializable_report()
                self._run.save(
                    update_fields=[
                        'status', 'finished_at', 'error_message', 'report'
                    ]
                )
            except Exception:
                pass

    def _strict_failure(self):
        return bool(
            self.report['errors']
            or self.report['conflicts']
            or self.report['drift']
            or self.report['files'].get('missing')
            or self.report['files'].get('hash_mismatch')
            or self.report['files'].get('outside_media_root')
            or self.report.get('baseline_deltas')
        )

    def _finish_report(self):
        self.report['finished_at'] = datetime.now(dt_timezone.utc).isoformat()
        self.report['files'] = dict(self.report['files'])
        reconciliation = {}
        if self.apply:
            try:
                reconciliation = {
                    'mapped_records': dict(
                        LegacyRecordMap.objects.filter(
                            source_alias=self.alias
                        )
                        .values('entity_type')
                        .annotate(total=Count('id'))
                        .values_list('entity_type', 'total')
                    ),
                    'legacy_conversations': (
                        LegacyConversation.objects.filter(
                            source_alias=self.alias
                        ).count()
                    ),
                    'legacy_quality_reports': (
                        LegacyQualityReport.objects.filter(
                            source_alias=self.alias
                        ).count()
                    ),
                }
            except Exception:
                reconciliation = {'error': 'reconciliation_unavailable'}
        self.report['reconciliation'] = reconciliation
        self.report['strict_failure'] = self._strict_failure()
        self._print_summary()

    def _write_report(self):
        if not self.json_path:
            return
        target = Path(self.json_path)
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, 'w', encoding='utf-8') as handle:
            json.dump(
                self._serializable_report(), handle, indent=2, sort_keys=True
            )
        self.stdout.write(f'  report: {target}')

    def _print_summary(self):
        self.stdout.write(
            f"Legacy migration ({self.report['mode']}) alias={self.alias}"
        )
        for entity in sorted(self.report['counts']):
            bucket = self.report['counts'][entity]
            summary = ' '.join(f'{key}={value}' for key, value in sorted(bucket.items()))
            self.stdout.write(f'  {entity}: {summary}')
        if self.report['files']:
            files = ' '.join(
                f'{key}={value}' for key, value in sorted(self.report['files'].items())
            )
            self.stdout.write(f'  files: {files}')
        if self.report['drift']:
            self.stdout.write(f"  drift: {self.report['drift']}")
        self.stdout.write(
            f"  conflicts: {len(self.report['conflicts'])} "
            f"errors: {len(self.report['errors'])}"
        )
        for warning in self.report['warnings']:
            self.stdout.write(f'  warning: {warning}')

    # -- phases -------------------------------------------------------------

    def _assert_required_tables(self):
        missing = []
        for name in REQUIRED_TABLES:
            if not self._table_exists(LEGACY_TABLES[name]):
                missing.append(name)
        if missing:
            self.report['errors'].append(
                'required_tables_missing:' + ','.join(missing)
            )
            raise CommandError(
                'Legacy schema incomplete: ' + ', '.join(missing)
            )

    def _migrate_users(self):
        for row in self._iter_rows(LEGACY_TABLES['users'], USER_COLUMNS):
            legacy_id = row['id']
            mapped = self._lookup('user', legacy_id)
            if mapped:
                if not self.apply or User.objects.filter(pk=mapped).exists():
                    self._bump('users', 'skipped')
                    continue
                self._conflict('user', legacy_id, 'stale_mapping')
                continue
            email = (row.get('email') or '').strip().lower()
            if not email:
                self._conflict('user', legacy_id, 'missing_email')
                continue
            existing = User.objects.filter(email__iexact=email).first()
            if existing:
                if self.adopt_existing_users:
                    self._store('user', legacy_id, existing.id)
                    self._bump('users', 'adopted')
                else:
                    self._conflict('user', legacy_id, 'email_exists')
                continue
            if not self.apply:
                self._store('user', legacy_id, uuid.uuid4())
                self._bump('users', 'would_create')
                continue
            try:
                with transaction.atomic():
                    legacy_active = to_bool(row.get('is_active'))
                    user = User(
                        id=uuid.uuid4(),
                        email=email,
                        first_name=(row.get('first_name') or '')[:50],
                        last_name=(row.get('last_name') or '')[:50],
                        # Unverified imported accounts stay inactive until the
                        # owner completes the email verification flow.
                        is_active=(
                            legacy_active and not self.require_email_verification
                        ),
                        is_staff=to_bool(row.get('is_staff')),
                        is_superuser=to_bool(row.get('is_superuser')),
                    )
                    # Preserve the existing password hash; never rehash here.
                    password_hash = row.get('password') or ''
                    if password_hash:
                        user.password = password_hash
                    else:
                        user.set_unusable_password()
                    created = to_datetime(row.get('date_joined')) or timezone.now()
                    user.created_at = created
                    if legacy_active and not self.require_email_verification:
                        user.email_verified_at = created
                    user.save()
                    self._store('user', legacy_id, user.id)
                self._bump('users', 'created')
            except IntegrityError:
                self._conflict('user', legacy_id, 'integrity_error')
            except Exception as exc:
                self._fail_row('user', legacy_id, exc)

    def _migrate_workspaces(self):
        for row in self._iter_rows(
            LEGACY_TABLES['workspaces'], WORKSPACE_COLUMNS
        ):
            legacy_id = row['id']
            mapped = self._lookup('organization', legacy_id)
            if mapped:
                if not self.apply or Organization.objects.filter(pk=mapped).exists():
                    self._bump('organizations', 'skipped')
                    continue
            slug = build_org_slug(legacy_id, row.get('name'))
            existing = Organization.objects.filter(slug=slug).first()
            if existing:
                # Do not adopt an unrelated tenant just because a slug
                # collides: that would merge ownership and documents. A
                # mapping row is the only safe way to identify a re-run.
                self._conflict('organization', legacy_id, 'slug_exists')
                continue
            if not self.apply:
                self._store('organization', legacy_id, uuid.uuid4())
                self._bump('organizations', 'would_create')
                continue
            try:
                with transaction.atomic():
                    org = Organization(
                        id=uuid.uuid4(),
                        name=(row.get('name') or 'Workspace')[:120],
                        slug=slug,
                    )
                    org.created_at = (
                        to_datetime(row.get('created_at')) or timezone.now()
                    )
                    org.save()
                    self._store('organization', legacy_id, org.id)
                self._bump('organizations', 'created')
            except IntegrityError:
                self._conflict('organization', legacy_id, 'slug_conflict')
            except Exception as exc:
                self._fail_row('organization', legacy_id, exc)

    def _migrate_memberships(self):
        for row in self._iter_rows(
            LEGACY_TABLES['memberships'], MEMBERSHIP_COLUMNS
        ):
            legacy_id = row['id']
            role = map_role(row.get('role'))
            if role is None:
                self._conflict('membership', legacy_id, 'unknown_role')
                continue
            org_id = self._lookup('organization', row.get('workspace_id'))
            user_id = self._lookup('user', row.get('user_id'))
            if not org_id or not user_id:
                self._conflict('membership', legacy_id, 'missing_reference')
                continue
            if not self.apply:
                self._bump('memberships', 'would_apply')
                continue
            if not Organization.objects.filter(pk=org_id).exists() or not (
                User.objects.filter(pk=user_id).exists()
            ):
                self._conflict('membership', legacy_id, 'missing_target')
                continue
            try:
                # Never overwrite a role changed in the new product.
                _, created = Membership.objects.get_or_create(
                    organization_id=org_id,
                    user_id=user_id,
                    defaults={'role': role},
                )
                self._bump('memberships', 'created' if created else 'skipped')
            except IntegrityError:
                self._conflict('membership', legacy_id, 'integrity_error')
            except Exception as exc:
                self._fail_row('membership', legacy_id, exc)

    def _texts_for(self, legacy_document_id):
        table = LEGACY_TABLES['document_texts']
        available = self._columns(table)
        if not available:
            return {}
        selected = [column for column in TEXT_COLUMNS if column in available]
        if 'revision' not in selected or 'document_id' not in selected:
            return {}
        projection = ', '.join(self.quote(column) for column in selected)
        sql = (
            f'SELECT {projection} FROM {self.quote(table)} '
            f'WHERE {self.quote("document_id")} = %s '
            f'ORDER BY {self.quote("revision")}'
        )
        with self.connection.cursor() as cursor:
            cursor.execute(sql, [legacy_document_id])
            raw = cursor.fetchall()
        texts = {}
        for row in raw:
            record = dict(zip(selected, row))
            revision = to_int(record.get('revision'))
            if revision is None or revision <= 0:
                continue
            texts[revision] = {
                'text': record.get('text'),
                'word_count': to_int(record.get('word_count')),
            }
        return texts

    def _migrate_documents(self):
        for row in self._iter_rows(
            LEGACY_TABLES['documents'], DOCUMENT_COLUMNS
        ):
            legacy_id = row['id']
            workspace_id = row.get('workspace_id')
            if workspace_id is not None:
                self._doc_workspace[legacy_id] = workspace_id
            mapped = self._lookup('document', legacy_id)
            if mapped:
                if not self.apply or KnowledgeDocument.objects.filter(
                    pk=mapped
                ).exists():
                    self._bump('documents', 'skipped')
                    continue
                self._conflict('document', legacy_id, 'stale_mapping')
                continue
            org_id = self._lookup('organization', workspace_id)
            if not org_id:
                self._conflict('document', legacy_id, 'missing_organization')
                continue
            if self.apply and not Organization.objects.filter(pk=org_id).exists():
                self._conflict('document', legacy_id, 'missing_organization')
                continue
            if self.apply:
                natural = KnowledgeDocument.objects.filter(
                    organization_id=org_id,
                    legacy_source_id=str(legacy_id),
                ).first()
                if natural:
                    self._store('document', legacy_id, natural.id)
                    self._bump('documents', 'skipped')
                    continue

            revision = to_int(row.get('revision'), 1) or 1
            doc_id = uuid.uuid4()
            file_info = self._prepare_original(row, doc_id, revision)
            try:
                texts = self._texts_for(legacy_id)
            except DatabaseError:
                texts = {}
                self._conflict('document', legacy_id, 'text_unavailable')

            if not self.apply:
                self._store('document', legacy_id, doc_id)
                self._bump('documents', 'would_create')
                self._record_file_outcome(file_info)
                continue

            try:
                with transaction.atomic():
                    document = self._build_document(
                        doc_id, row, org_id, file_info, revision, texts
                    )
                    document.save()
                    self._create_revisions(
                        document, file_info, revision, texts
                    )
                    self._store(
                        'document',
                        legacy_id,
                        document.id,
                        checksum=document.content_hash or '',
                    )
                    if self.enqueue and file_info['status'] == 'present':
                        self._enqueue_ingest(document)
                self._bump('documents', 'created')
            except IntegrityError:
                self._conflict('document', legacy_id, 'integrity_error')
            except Exception as exc:
                self._fail_row('document', legacy_id, exc)
            self._record_file_outcome(file_info)

    def _build_document(self, doc_id, row, org_id, file_info, revision, texts):
        legacy_type = str(row.get('file_type') or '').strip().lower()
        new_type = map_file_type(legacy_type) or 'article'
        owner_id = self._lookup('user', row.get('user_id'))
        if owner_id and not User.objects.filter(pk=owner_id).exists():
            owner_id = None
        present = file_info['status'] == 'present'
        active = to_int(row.get('active_revision'))
        valid_revisions = set(texts)
        valid_revisions.add(revision)
        if active not in valid_revisions:
            active = None
        return KnowledgeDocument(
            id=doc_id,
            organization_id=org_id,
            owner_id=owner_id,
            title=(row.get('title') or 'Untitled')[:255],
            file=file_info.get('file') if present else None,
            file_type=new_type,
            file_size_bytes=file_info.get('size') if present else None,
            content_hash=(
                (file_info.get('hash') or '')
                if present
                else (row.get('content_hash') or '')
            ),
            classification=KnowledgeDocument.CLASSIFICATION_INTERNAL,
            # Approval is never invented: everything starts as a draft.
            approval_status=KnowledgeDocument.APPROVAL_DRAFT,
            revision=max(valid_revisions),
            active_revision=active,
            created_at=to_datetime(row.get('created_at')) or timezone.now(),
            legacy_source_id=str(row['id']),
            requires_reupload=not present,
            legacy_metadata={
                'source_alias': self.alias,
                'legacy_document_id': row['id'],
                'legacy_file_type': legacy_type,
                'legacy_remote_id': row.get('remote_id'),
                'legacy_remote_url_present': bool(row.get('remote_url')),
                'legacy_ingestion_status': row.get('ingestion_status'),
                'legacy_chunk_count': row.get('chunk_count'),
                'legacy_failure_reason': row.get('failure_reason'),
                'legacy_content_hash': row.get('content_hash'),
                'file_status': file_info.get('status'),
                'file_reason': file_info.get('reason'),
                'imported_at': timezone.now().isoformat(),
            },
        )

    def _create_revisions(self, document, file_info, revision, texts):
        present = file_info['status'] == 'present'
        revisions = set(texts)
        revisions.add(revision)
        objects = []
        for number in sorted(revisions):
            is_current = number == revision
            text = texts.get(number, {})
            objects.append(
                DocumentRevision(
                    document=document,
                    revision=number,
                    file=(file_info.get('file') or '') if is_current and present else '',
                    file_size_bytes=(
                        (file_info.get('size') or 0)
                        if is_current and present
                        else 0
                    ),
                    content_hash=(
                        (file_info.get('hash') or '')
                        if is_current and present
                        else ''
                    ),
                    extracted_text=text.get('text'),
                    word_count=text.get('word_count'),
                    # Embeddings are rebuilt from originals in the ingestion
                    # pipeline; do not claim a model/dimension here.
                    embedding_model='',
                    embedding_dimensions=0,
                )
            )
        DocumentRevision.objects.bulk_create(objects)

    def _prepare_original(self, row, doc_id, revision):
        legacy_path = row.get('file')
        if not legacy_path:
            return {'status': 'missing', 'reason': 'no_file_field'}
        resolved = resolve_media_path(self.media_root, legacy_path)
        if resolved is None:
            return {'status': 'outside_media_root', 'reason': 'outside_media_root'}
        if not resolved.exists():
            return {'status': 'missing', 'reason': 'file_not_found'}
        try:
            size = resolved.stat().st_size
            source_hash = sha256_file(resolved)
        except OSError:
            return {'status': 'unreadable', 'reason': 'unreadable'}
        destination = build_destination_name(
            doc_id, revision, os.path.basename(legacy_path)
        )
        info = {
            'status': 'present',
            'file': destination,
            'size': size,
            'hash': source_hash,
            'copied': False,
            'reused': False,
            'reason': '',
        }
        if not self.copy_files:
            return {
                **info,
                'status': 'not_copied',
                'reason': 'copy_disabled',
                'file': None,
            }
        if not self.apply:
            return info
        try:
            if default_storage.exists(destination):
                if self.verify_copies:
                    with default_storage.open(destination, 'rb') as handle:
                        existing_hash = sha256_stream(handle)
                    if existing_hash != source_hash:
                        return {
                            **info,
                            'status': 'conflict',
                            'reason': 'destination_hash_mismatch',
                        }
                info['reused'] = True
                return info
            with resolved.open('rb') as handle:
                saved = default_storage.save(destination, File(handle))
            info['file'] = saved
            if self.verify_copies:
                with default_storage.open(saved, 'rb') as handle:
                    if sha256_stream(handle) != source_hash:
                        return {
                            **info,
                            'status': 'hash_mismatch',
                            'reason': 'post_copy_hash_mismatch',
                        }
            info['copied'] = True
            return info
        except Exception as exc:
            return {
                **info,
                'status': 'copy_error',
                'reason': exc.__class__.__name__,
            }

    def _record_file_outcome(self, info):
        status = info.get('status') or 'unknown'
        self.report['files'][status] = self.report['files'].get(status, 0) + 1
        if info.get('copied'):
            self.report['files']['copied'] = (
                self.report['files'].get('copied', 0) + 1
            )
        if info.get('reused'):
            self.report['files']['reused'] = (
                self.report['files'].get('reused', 0) + 1
            )

    def _enqueue_ingest(self, document):
        doc_id = str(document.id)
        existing = Job.objects.filter(
            organization_id=document.organization_id,
            job_type=Job.TYPE_INGEST_DOCUMENT,
            status__in=[
                Job.STATUS_QUEUED,
                Job.STATUS_CLAIMED,
                Job.STATUS_RUNNING,
            ],
        ).only('payload')
        for job in existing:
            if (job.payload or {}).get('document_id') == doc_id:
                self._bump('jobs', 'skipped')
                return
        Job.objects.create(
            organization_id=document.organization_id,
            job_type=Job.TYPE_INGEST_DOCUMENT,
            payload={
                'document_id': doc_id,
                'revision': document.revision,
                'source': 'legacy_migration',
            },
        )
        self._bump('jobs', 'created')

    # -- historical archives ------------------------------------------------

    def _migrate_conversations(self):
        if self._table_exists(LEGACY_TABLES['chat_history']):
            self._migrate_chat_history()
        if self._table_exists(LEGACY_TABLES['global_questions']):
            self._migrate_global_questions()

    def _migrate_chat_history(self):
        for row in self._iter_rows(
            LEGACY_TABLES['chat_history'], CHAT_COLUMNS
        ):
            legacy_id = row['id']
            self._chat_user[legacy_id] = self._lookup(
                'user', row.get('user_id')
            )
            if self.apply and LegacyConversation.objects.filter(
                source_alias=self.alias,
                source_kind=LegacyConversation.SOURCE_CHAT_HISTORY,
                legacy_source_id=str(legacy_id),
            ).exists():
                self._bump('conversations', 'skipped')
                continue
            document_id = self._lookup('document', row.get('document_id'))
            workspace_id = self._doc_workspace.get(row.get('document_id'))
            org_id = (
                self._lookup('organization', workspace_id)
                if workspace_id is not None
                else None
            )
            user_id = self._chat_user[legacy_id]
            if not self.apply:
                self._bump('conversations', 'would_create')
                continue
            if org_id and not Organization.objects.filter(pk=org_id).exists():
                org_id = None
            if user_id and not User.objects.filter(pk=user_id).exists():
                user_id = None
            if document_id and not KnowledgeDocument.objects.filter(
                pk=document_id
            ).exists():
                document_id = None
            try:
                _, created = LegacyConversation.objects.get_or_create(
                    source_alias=self.alias,
                    source_kind=LegacyConversation.SOURCE_CHAT_HISTORY,
                    legacy_source_id=str(legacy_id),
                    defaults={
                        'organization_id': org_id,
                        'user_id': user_id,
                        'document_id': document_id,
                        'question': row.get('question') or '',
                        'answer': row.get('answer') or '',
                        'legacy_sources': parse_json(
                            row.get('sources'), list
                        ),
                        'citation_status': (
                            LegacyConversation.CITATION_UNVERIFIED
                        ),
                        'needs_review': org_id is None,
                        'legacy_created_at': to_datetime(
                            row.get('created_at')
                        ),
                    },
                )
                self._bump(
                    'conversations', 'created' if created else 'skipped'
                )
            except IntegrityError:
                self._conflict('conversation', legacy_id, 'integrity_error')
            except Exception as exc:
                self._fail_row('conversation', legacy_id, exc)

    def _migrate_global_questions(self):
        for row in self._iter_rows(
            LEGACY_TABLES['global_questions'], GLOBAL_COLUMNS
        ):
            legacy_id = row['id']
            self._global_user[legacy_id] = self._lookup(
                'user', row.get('user_id')
            )
            if self.apply and LegacyConversation.objects.filter(
                source_alias=self.alias,
                source_kind=LegacyConversation.SOURCE_GLOBAL_QUESTION,
                legacy_source_id=str(legacy_id),
            ).exists():
                self._bump('conversations', 'skipped')
                continue
            if not self.apply:
                self._bump('conversations', 'would_create')
                continue
            user_id = self._global_user[legacy_id]
            if user_id and not User.objects.filter(pk=user_id).exists():
                user_id = None
            try:
                _, created = LegacyConversation.objects.get_or_create(
                    source_alias=self.alias,
                    source_kind=LegacyConversation.SOURCE_GLOBAL_QUESTION,
                    legacy_source_id=str(legacy_id),
                    defaults={
                        'organization_id': None,
                        'user_id': user_id,
                        'document_id': None,
                        'question': row.get('question') or '',
                        'answer': '',
                        'legacy_sources': parse_json(
                            row.get('sources'), list
                        ),
                        'citation_status': (
                            LegacyConversation.CITATION_UNVERIFIED
                        ),
                        # A global question has no single tenant.
                        'needs_review': True,
                        'legacy_created_at': to_datetime(
                            row.get('created_at')
                        ),
                    },
                )
                self._bump(
                    'conversations', 'created' if created else 'skipped'
                )
            except IntegrityError:
                self._conflict('conversation', legacy_id, 'integrity_error')
            except Exception as exc:
                self._fail_row('conversation', legacy_id, exc)

    def _migrate_quality_reports(self):
        table = LEGACY_TABLES['quality_reports']
        if not self._table_exists(table):
            return
        for row in self._iter_rows(table, REPORT_COLUMNS):
            legacy_id = row['id']
            if self.apply and LegacyQualityReport.objects.filter(
                source_alias=self.alias, legacy_source_id=str(legacy_id)
            ).exists():
                self._bump('quality_reports', 'skipped')
                continue
            document_id = self._lookup('document', row.get('document_id'))
            workspace_id = self._doc_workspace.get(row.get('document_id'))
            org_id = (
                self._lookup('organization', workspace_id)
                if workspace_id is not None
                else None
            )
            reporter_id = None
            history_id = row.get('history_id')
            if history_id is not None:
                reporter_id = self._chat_user.get(history_id)
            else:
                reporter_id = self._global_user.get(
                    row.get('global_question_id')
                )
            if not self.apply:
                self._bump('quality_reports', 'would_create')
                continue
            if org_id and not Organization.objects.filter(pk=org_id).exists():
                org_id = None
            if document_id and not KnowledgeDocument.objects.filter(
                pk=document_id
            ).exists():
                document_id = None
            if reporter_id and not User.objects.filter(pk=reporter_id).exists():
                reporter_id = None
            try:
                _, created = LegacyQualityReport.objects.get_or_create(
                    source_alias=self.alias,
                    legacy_source_id=str(legacy_id),
                    defaults={
                        'organization_id': org_id,
                        'document_id': document_id,
                        'user_id': reporter_id,
                        'reason': row.get('reason') or '',
                        'legacy_revision': to_int(row.get('revision')),
                        'legacy_chunk_id': (
                            str(row.get('chunk_id') or '')[:255]
                        ),
                        'resolved': to_bool(row.get('resolved')),
                        'needs_review': org_id is None,
                        'legacy_created_at': to_datetime(
                            row.get('created_at')
                        ),
                    },
                )
                self._bump(
                    'quality_reports', 'created' if created else 'skipped'
                )
            except IntegrityError:
                self._conflict(
                    'quality_report', legacy_id, 'integrity_error'
                )
            except Exception as exc:
                self._fail_row('quality_report', legacy_id, exc)

    # -- post checks --------------------------------------------------------

    def _post_checks(self):
        if not self.apply:
            return
        org_ids = list(
            LegacyRecordMap.objects.filter(
                source_alias=self.alias, entity_type='organization'
            ).values_list('new_id', flat=True)
        )
        if org_ids:
            orphans = (
                Organization.objects.filter(id__in=org_ids)
                .annotate(
                    owner_count=Count(
                        'memberships',
                        filter=Q(memberships__role=Membership.ROLE_OWNER),
                    )
                )
                .filter(owner_count=0)
            )
            orphan_ids = list(orphans.values_list('id', flat=True))
            if orphan_ids:
                Organization.objects.filter(id__in=orphan_ids).update(
                    is_active=False
                )
                self.report['warnings'].append(
                    f'organizations_without_owner:{len(orphan_ids)}'
                )
        reupload = KnowledgeDocument.objects.filter(
            legacy_source_id__isnull=False, requires_reupload=True
        ).count()
        if reupload:
            self.report['warnings'].append(
                f'documents_requiring_reupload:{reupload}'
            )
        if self.options['baseline']:
            self._compare_baseline(self.options['baseline'])

    def _compare_baseline(self, baseline_path):
        try:
            with open(baseline_path, encoding='utf-8') as handle:
                baseline = json.load(handle)
        except (OSError, ValueError) as exc:
            self.report['warnings'].append(
                f'baseline_unreadable:{exc.__class__.__name__}'
            )
            return
        deltas = {}
        for key, value in self.report['source_counts_before'].items():
            previous = baseline.get('counts', {}).get(key)
            if previous is not None and previous != value:
                deltas[key] = {'inventory': previous, 'current': value}
        self.report['baseline_deltas'] = deltas
        if deltas:
            self.report['warnings'].append('baseline_drift')
