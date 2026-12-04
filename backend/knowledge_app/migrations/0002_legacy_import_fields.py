# Legacy import provenance fields for KnowledgeDocument.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('knowledge_app', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='knowledgedocument',
            name='legacy_source_id',
            field=models.CharField(blank=True, max_length=100, null=True),
        ),
        migrations.AddField(
            model_name='knowledgedocument',
            name='requires_reupload',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='knowledgedocument',
            name='legacy_metadata',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddConstraint(
            model_name='knowledgedocument',
            constraint=models.UniqueConstraint(
                condition=models.Q(('legacy_source_id__isnull', False)),
                fields=('organization', 'legacy_source_id'),
                name='unique_legacy_source_per_org',
            ),
        ),
    ]
