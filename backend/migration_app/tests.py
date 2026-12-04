import hashlib
import json
import tempfile
from datetime import timezone as dt_timezone
from pathlib import Path
from unittest import mock

from django.contrib.auth.hashers import check_password, make_password
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from core_app.models import Membership, Organization, User
from jobs_app.models import Job
from knowledge_app.models import DocumentRevision, KnowledgeDocument
from migration_app import services
from migration_app.models import (
    LegacyConversation,
    LegacyQualityReport,
    LegacyRecordMap,
    MigrationRun,
)


class MigrationHelperTests(SimpleTestCase):
    def test_map_role_known(self):
        self.assertEqual(services.map_role('owner'), 'owner')
        self.assertEqual(services.map_role('editor'), 'knowledge_manager')
        self.assertEqual(services.map_role('viewer'), 'support_agent')

    def test_map_role_unknown(self):
        self.assertIsNone(services.map_role('superuser'))
        self.assertIsNone(services.map_role(None))

    def test_map_file_type_known_and_unknown(self):
        self.assertEqual(services.map_file_type('PDF'), 'pdf')
        self.assertEqual(services.map_file_type('gdoc'), 'article')
        self.assertIsNone(services.map_file_type('exe'))

    def test_build_org_slug_is_deterministic_and_unique(self):
        first = services.build_org_slug(7, 'Acme Support')
        second = services.build_org_slug(7, 'Acme Support')
        other = services.build_org_slug(8, 'Acme Support')
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertLessEqual(len(first), 60)
        self.assertIn('-ws7', first)

    def test_build_org_slug_handles_empty_name(self):
        slug = services.build_org_slug(3, '')
        self.assertTrue(slug.startswith('workspace'))
        self.assertLessEqual(len(slug), 60)

    def test_build_destination_name_sanitizes_traversal(self):
        name = services.build_destination_name(
            '00000000-0000-0000-0000-000000000000',
            2,
            '../../etc/pass wd.pdf',
        )
        self.assertNotIn('..', name)
        self.assertNotIn(' ', name)
        self.assertLessEqual(len(name), 240)
        self.assertIn('/r2/', name)

    def test_to_datetime_parses_iso_and_makes_aware(self):
        parsed = services.to_datetime('2025-01-02 03:04:05')
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.tzinfo, dt_timezone.utc)
        self.assertEqual(parsed.year, 2025)

    def test_to_datetime_rejects_garbage(self):
        self.assertIsNone(services.to_datetime('not-a-date'))

    def test_parse_json_accepts_text_and_passthrough(self):
        self.assertEqual(services.parse_json('[1, 2]', list), [1, 2])
        self.assertEqual(services.parse_json(['a'], list), ['a'])
        self.assertEqual(services.parse_json('{bad', list), [])

    def test_sha256_file_matches_hashlib(self):
        payload = b'legacy-migration-check'
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'original.pdf'
            path.write_bytes(payload)
            self.assertEqual(
                services.sha256_file(path),
                hashlib.sha256(payload).hexdigest(),
            )


class MappingModelTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Acme', slug='acme')

    def test_mapping_is_unique_per_source_entity_and_legacy_id(self):
        LegacyRecordMap.objects.create(
            source_alias='default',
            entity_type='user',
            legacy_id='1',
            new_id=None,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                LegacyRecordMap.objects.create(
                    source_alias='default',
                    entity_type='user',
                    legacy_id='1',
                    new_id=None,
                )

    def test_mapping_allows_same_legacy_id_across_sources(self):
        LegacyRecordMap.objects.create(
            source_alias='one', entity_type='user', legacy_id='1'
        )
        LegacyRecordMap.objects.create(
            source_alias='two', entity_type='user', legacy_id='1'
        )
        self.assertEqual(LegacyRecordMap.objects.count(), 2)

    def test_document_legacy_source_is_unique_per_org(self):
        KnowledgeDocument.objects.create(
            organization=self.org,
            title='One',
            file_type='pdf',
            content_hash='a' * 64,
            legacy_source_id='42',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                KnowledgeDocument.objects.create(
                    organization=self.org,
                    title='Two',
                    file_type='pdf',
                    content_hash='b' * 64,
                    legacy_source_id='42',
                )

    def test_legacy_conversation_archives_unverified_without_tenant(self):
        conversation = LegacyConversation.objects.create(
            source_alias='default',
            source_kind=LegacyConversation.SOURCE_GLOBAL_QUESTION,
            legacy_source_id='9',
            question='How do I rotate a key?',
            needs_review=True,
        )
        self.assertEqual(
            conversation.citation_status,
            LegacyConversation.CITATION_UNVERIFIED,
        )
        self.assertIsNone(conversation.organization_id)
        self.assertTrue(conversation.needs_review)


LEGACY_SCHEMA = (
    """
    CREATE TABLE auth_app_userprofile (
        id integer PRIMARY KEY AUTOINCREMENT,
        email varchar(254) NOT NULL UNIQUE,
        first_name varchar(30) NOT NULL,
        last_name varchar(30) NOT NULL,
        password varchar(128) NOT NULL,
        is_active bool NOT NULL,
        is_staff bool NOT NULL,
        is_superuser bool NOT NULL,
        date_joined datetime NOT NULL
    )
    """,
    """
    CREATE TABLE workspaces (
        id integer PRIMARY KEY AUTOINCREMENT,
        name varchar(120) NOT NULL,
        owner_id integer NOT NULL,
        is_personal bool NOT NULL,
        created_at datetime NOT NULL
    )
    """,
    """
    CREATE TABLE workspace_memberships (
        id integer PRIMARY KEY AUTOINCREMENT,
        workspace_id integer NOT NULL,
        user_id integer NOT NULL,
        role varchar(10) NOT NULL
    )
    """,
    """
    CREATE TABLE documents (
        id integer PRIMARY KEY AUTOINCREMENT,
        user_id integer NOT NULL,
        workspace_id integer NOT NULL,
        title varchar(255) NOT NULL,
        file varchar(100),
        file_type varchar(10) NOT NULL,
        remote_id varchar(255),
        remote_url varchar(200),
        created_at datetime NOT NULL,
        revision integer NOT NULL,
        content_hash varchar(64) NOT NULL,
        ingestion_status varchar(16) NOT NULL,
        active_revision integer,
        chunk_count integer,
        failure_reason varchar(96) NOT NULL
    )
    """,
    """
    CREATE TABLE document_texts (
        id integer PRIMARY KEY AUTOINCREMENT,
        document_id integer NOT NULL,
        revision integer NOT NULL,
        text text NOT NULL,
        word_count integer NOT NULL
    )
    """,
    """
    CREATE TABLE chat_history (
        id integer PRIMARY KEY AUTOINCREMENT,
        user_id integer NOT NULL,
        document_id integer NOT NULL,
        question text NOT NULL,
        answer text NOT NULL,
        sources text NOT NULL,
        created_at datetime NOT NULL
    )
    """,
    """
    CREATE TABLE feedback_app_globalquestion (
        id integer PRIMARY KEY AUTOINCREMENT,
        user_id integer NOT NULL,
        question text NOT NULL,
        sources text NOT NULL,
        created_at datetime NOT NULL
    )
    """,
    """
    CREATE TABLE feedback_app_qualityreport (
        id integer PRIMARY KEY AUTOINCREMENT,
        document_id integer NOT NULL,
        global_question_id integer,
        history_id integer,
        revision integer NOT NULL,
        chunk_id varchar(255) NOT NULL,
        reason varchar(500) NOT NULL,
        resolved bool NOT NULL,
        created_at datetime NOT NULL
    )
    """,
)

LEGACY_TABLE_NAMES = (
    'auth_app_userprofile',
    'workspaces',
    'workspace_memberships',
    'documents',
    'document_texts',
    'chat_history',
    'feedback_app_globalquestion',
    'feedback_app_qualityreport',
)


class MigrationApplyTests(TransactionTestCase):
    """End-to-end import against a synthetic SQLite legacy schema.

    PostgreSQL uses the same SQL statements through the command's
    information_schema branch; this test is skipped there because it creates
    raw SQLite tables.
    """

    def setUp(self):
        if connection.vendor != 'sqlite':
            self.skipTest('synthetic legacy schema is SQLite-specific')
        with connection.cursor() as cursor:
            for statement in LEGACY_SCHEMA:
                cursor.execute(statement)
        self.addCleanup(self._drop_legacy_tables)

    def _drop_legacy_tables(self):
        with connection.cursor() as cursor:
            for table in LEGACY_TABLE_NAMES:
                cursor.execute(f'DROP TABLE IF EXISTS {table}')

    def _seed(self, media_root):
        source = Path(media_root) / 'documents' / '2025' / '01' / 'manual.pdf'
        source.parent.mkdir(parents=True)
        source.write_bytes(b'%PDF-1.4 legacy original')
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        password = make_password('LegacyPass123')
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO auth_app_userprofile '
                '(id, email, first_name, last_name, password, is_active, '
                ' is_staff, is_superuser, date_joined) '
                'VALUES (1, %s, %s, %s, %s, 1, 0, 0, %s)',
                [
                    'owner@example.com',
                    'Owner',
                    'Person',
                    password,
                    '2025-01-02 03:04:05',
                ],
            )
            cursor.execute(
                'INSERT INTO workspaces '
                '(id, name, owner_id, is_personal, created_at) '
                'VALUES (1, %s, 1, 0, %s)',
                ['Acme Support', '2025-01-02 03:04:05'],
            )
            cursor.execute(
                'INSERT INTO workspace_memberships '
                '(id, workspace_id, user_id, role) VALUES (1, 1, 1, %s)',
                ['owner'],
            )
            cursor.execute(
                'INSERT INTO documents '
                '(id, user_id, workspace_id, title, file, file_type, '
                ' remote_id, remote_url, created_at, revision, content_hash, '
                ' ingestion_status, active_revision, chunk_count, '
                ' failure_reason) '
                'VALUES (1, 1, 1, %s, %s, %s, NULL, NULL, %s, 2, %s, '
                '        %s, 2, 12, %s)',
                [
                    'Install guide',
                    'documents/2025/01/manual.pdf',
                    'pdf',
                    '2025-01-03 04:05:06',
                    source_hash,
                    'ready',
                    '',
                ],
            )
            cursor.execute(
                'INSERT INTO documents '
                '(id, user_id, workspace_id, title, file, file_type, '
                ' remote_id, remote_url, created_at, revision, content_hash, '
                ' ingestion_status, active_revision, chunk_count, '
                ' failure_reason) '
                'VALUES (2, 1, 1, %s, %s, %s, NULL, NULL, %s, 1, %s, '
                '        %s, 1, 0, %s)',
                [
                    'Missing original',
                    'documents/2025/01/gone.pdf',
                    'pdf',
                    '2025-01-04 05:06:07',
                    'f' * 64,
                    'failed',
                    'file_not_found',
                ],
            )
            cursor.execute(
                'INSERT INTO document_texts '
                '(id, document_id, revision, text, word_count) '
                'VALUES (1, 1, 1, %s, 3)',
                ['Revision one text'],
            )
            cursor.execute(
                'INSERT INTO document_texts '
                '(id, document_id, revision, text, word_count) '
                'VALUES (2, 1, 2, %s, 3)',
                ['Revision two text'],
            )
            cursor.execute(
                'INSERT INTO chat_history '
                '(id, user_id, document_id, question, answer, sources, '
                ' created_at) '
                'VALUES (1, 1, 1, %s, %s, %s, %s)',
                [
                    'How do I install it?',
                    'Run the installer.',
                    json.dumps([{'document_id': 1, 'revision': 2}]),
                    '2025-01-05 06:07:08',
                ],
            )
            cursor.execute(
                'INSERT INTO feedback_app_globalquestion '
                '(id, user_id, question, sources, created_at) '
                'VALUES (1, 1, %s, %s, %s)',
                [
                    'What is the warranty?',
                    json.dumps([]),
                    '2025-01-06 07:08:09',
                ],
            )
            cursor.execute(
                'INSERT INTO feedback_app_qualityreport '
                '(id, document_id, global_question_id, history_id, revision, '
                ' chunk_id, reason, resolved, created_at) '
                'VALUES (1, 1, NULL, 1, 2, %s, %s, 0, %s)',
                ['chunk-2', 'Wrong version', '2025-01-07 08:09:10'],
            )

    def test_apply_imports_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as media_root:
            self._seed(media_root)
            storage = FileSystemStorage(location=media_root)
            report_path = Path(media_root) / 'report.json'
            with mock.patch(
                'migration_app.management.commands.migrate_legacy.default_storage',
                storage,
            ):
                call_command(
                    'migrate_legacy',
                    apply=True,
                    media_root=media_root,
                    json_path=str(report_path),
                )

            user = User.objects.get(email='owner@example.com')
            self.assertTrue(check_password('LegacyPass123', user.password))
            self.assertIsNotNone(user.email_verified_at)

            organization = Organization.objects.get(slug='acme-support-ws1')
            membership = Membership.objects.get(organization=organization)
            self.assertEqual(membership.user_id, user.id)
            self.assertEqual(membership.role, Membership.ROLE_OWNER)

            document = KnowledgeDocument.objects.get(legacy_source_id='1')
            self.assertEqual(document.organization_id, organization.id)
            self.assertEqual(document.owner_id, user.id)
            self.assertEqual(document.approval_status, 'draft')
            self.assertEqual(document.classification, 'internal_only')
            self.assertFalse(document.requires_reupload)
            self.assertTrue(storage.exists(document.file))
            self.assertEqual(
                document.content_hash,
                hashlib.sha256(
                    (Path(media_root) / 'documents/2025/01/manual.pdf')
                    .read_bytes()
                ).hexdigest(),
            )
            revisions = list(
                document.revisions.order_by('revision')
            )
            self.assertEqual([r.revision for r in revisions], [1, 2])
            self.assertEqual(revisions[0].extracted_text, 'Revision one text')
            self.assertEqual(revisions[1].extracted_text, 'Revision two text')
            self.assertTrue(revisions[1].file)
            self.assertEqual(revisions[1].embedding_dimensions, 0)

            missing = KnowledgeDocument.objects.get(legacy_source_id='2')
            self.assertTrue(missing.requires_reupload)
            self.assertIsNone(missing.file)
            self.assertEqual(missing.content_hash, 'f' * 64)

            jobs = Job.objects.filter(
                job_type=Job.TYPE_INGEST_DOCUMENT,
                payload__document_id=str(document.id),
            )
            self.assertEqual(jobs.count(), 1)

            chat = LegacyConversation.objects.get(
                source_kind=LegacyConversation.SOURCE_CHAT_HISTORY,
                legacy_source_id='1',
            )
            self.assertEqual(chat.organization_id, organization.id)
            self.assertEqual(chat.document_id, document.id)
            self.assertEqual(
                chat.citation_status, LegacyConversation.CITATION_UNVERIFIED
            )
            self.assertFalse(chat.needs_review)

            global_question = LegacyConversation.objects.get(
                source_kind=LegacyConversation.SOURCE_GLOBAL_QUESTION,
                legacy_source_id='1',
            )
            self.assertIsNone(global_question.organization_id)
            self.assertTrue(global_question.needs_review)

            report = LegacyQualityReport.objects.get(legacy_source_id='1')
            self.assertEqual(report.organization_id, organization.id)
            self.assertEqual(report.document_id, document.id)
            self.assertEqual(report.user_id, user.id)

            report_data = json.loads(report_path.read_text(encoding='utf-8'))
            self.assertEqual(report_data['mode'], 'apply')
            self.assertEqual(report_data['files']['copied'], 1)
            self.assertEqual(report_data['files']['missing'], 1)
            self.assertFalse(report_data['drift'])
            self.assertEqual(MigrationRun.objects.count(), 1)

            # A second apply must not duplicate anything.
            with mock.patch(
                'migration_app.management.commands.migrate_legacy.default_storage',
                storage,
            ):
                call_command(
                    'migrate_legacy',
                    apply=True,
                    media_root=media_root,
                )
            self.assertEqual(User.objects.count(), 1)
            self.assertEqual(Organization.objects.count(), 1)
            self.assertEqual(Membership.objects.count(), 1)
            self.assertEqual(KnowledgeDocument.objects.count(), 2)
            self.assertEqual(DocumentRevision.objects.count(), 3)
            self.assertEqual(Job.objects.count(), 1)
            self.assertEqual(LegacyConversation.objects.count(), 2)
            self.assertEqual(LegacyQualityReport.objects.count(), 1)
            self.assertEqual(
                LegacyRecordMap.objects.filter(
                    entity_type='document'
                ).count(),
                2,
            )


class MigrationCommandTests(TestCase):
    def test_dry_run_without_legacy_tables_fails_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / 'migration.json'
            with self.assertRaises(CommandError):
                call_command('migrate_legacy', json_path=str(report_path))

            self.assertTrue(report_path.exists())
            report = json.loads(report_path.read_text(encoding='utf-8'))
            self.assertEqual(report['mode'], 'dry_run')
            self.assertTrue(
                any(
                    error.startswith('required_tables_missing')
                    for error in report['errors']
                )
            )
            self.assertEqual(MigrationRun.objects.count(), 0)

    def test_apply_without_legacy_tables_does_not_create_a_run(self):
        with self.assertRaises(CommandError):
            call_command('migrate_legacy', apply=True)
        self.assertEqual(MigrationRun.objects.count(), 0)
