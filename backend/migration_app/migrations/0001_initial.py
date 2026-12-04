# Generated for the PrivAI B2B SaaS legacy migration app.
import uuid

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('core_app', '0001_initial'),
        ('knowledge_app', '0002_legacy_import_fields'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='MigrationRun',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('mode', models.CharField(choices=[('dry_run', 'Dry Run'), ('apply', 'Apply')], max_length=20)),
                ('status', models.CharField(choices=[('running', 'Running'), ('completed', 'Completed'), ('failed', 'Failed')], default='running', max_length=20)),
                ('source_alias', models.CharField(max_length=60)),
                ('started_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('finished_at', models.DateTimeField(blank=True, null=True)),
                ('counts', models.JSONField(blank=True, default=dict)),
                ('report', models.JSONField(blank=True, default=dict)),
                ('error_message', models.TextField(blank=True)),
            ],
            options={
                'db_table': 'migration_runs',
                'ordering': ['-started_at'],
            },
        ),
        migrations.CreateModel(
            name='LegacyRecordMap',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('source_alias', models.CharField(default='default', max_length=60)),
                ('entity_type', models.CharField(max_length=40)),
                ('legacy_id', models.CharField(max_length=100)),
                ('new_id', models.UUIDField(blank=True, null=True)),
                ('checksum', models.CharField(blank=True, max_length=64)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'legacy_record_map',
                'ordering': ['entity_type', 'legacy_id'],
            },
        ),
        migrations.CreateModel(
            name='LegacyConversation',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('source_alias', models.CharField(default='default', max_length=60)),
                ('legacy_source_id', models.CharField(max_length=100)),
                ('source_kind', models.CharField(choices=[('chat_history', 'Document Chat'), ('global_question', 'Global Question')], max_length=20)),
                ('question', models.TextField()),
                ('answer', models.TextField(blank=True)),
                ('legacy_sources', models.JSONField(blank=True, default=list)),
                ('citation_status', models.CharField(choices=[('unverified', 'Unverified (legacy)')], default='unverified', max_length=20)),
                ('needs_review', models.BooleanField(default=False)),
                ('legacy_created_at', models.DateTimeField(blank=True, null=True)),
                ('imported_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='legacy_conversations', to='knowledge_app.knowledgedocument')),
                ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='legacy_conversations', to='core_app.organization')),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='legacy_conversations', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'legacy_conversations',
                'ordering': ['-legacy_created_at', '-imported_at'],
            },
        ),
        migrations.CreateModel(
            name='LegacyQualityReport',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('source_alias', models.CharField(default='default', max_length=60)),
                ('legacy_source_id', models.CharField(max_length=100)),
                ('reason', models.TextField(blank=True)),
                ('legacy_revision', models.PositiveIntegerField(blank=True, null=True)),
                ('legacy_chunk_id', models.CharField(blank=True, max_length=255)),
                ('resolved', models.BooleanField(default=False)),
                ('needs_review', models.BooleanField(default=False)),
                ('legacy_created_at', models.DateTimeField(blank=True, null=True)),
                ('imported_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='legacy_quality_reports', to='knowledge_app.knowledgedocument')),
                ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='legacy_quality_reports', to='core_app.organization')),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='legacy_quality_reports', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'legacy_quality_reports',
                'ordering': ['-legacy_created_at', '-imported_at'],
            },
        ),
        migrations.AddConstraint(
            model_name='legacyrecordmap',
            constraint=models.UniqueConstraint(fields=('source_alias', 'entity_type', 'legacy_id'), name='unique_legacy_mapping_per_source'),
        ),
        migrations.AddIndex(
            model_name='legacyrecordmap',
            index=models.Index(fields=['entity_type', 'new_id'], name='legacy_map_entity_new_idx'),
        ),
        migrations.AddConstraint(
            model_name='legacyconversation',
            constraint=models.UniqueConstraint(fields=('source_alias', 'source_kind', 'legacy_source_id'), name='unique_legacy_conversation_per_source'),
        ),
        migrations.AddIndex(
            model_name='legacyconversation',
            index=models.Index(fields=['organization', 'legacy_created_at'], name='legacy_conv_org_created_idx'),
        ),
        migrations.AddConstraint(
            model_name='legacyqualityreport',
            constraint=models.UniqueConstraint(fields=('source_alias', 'legacy_source_id'), name='unique_legacy_report_per_source'),
        ),
        migrations.AddIndex(
            model_name='legacyqualityreport',
            index=models.Index(fields=['organization', 'resolved'], name='legacy_report_org_resolved_idx'),
        ),
    ]
