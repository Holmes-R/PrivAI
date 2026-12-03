import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("document_app", "0006_document_workspace")]
    operations = [
        migrations.AlterField(
            model_name="document",
            name="workspace",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="documents",
                to="auth_app.workspace",
            ),
        ),
    ]
