import django.db.models.deletion
from django.db import migrations, models


def assign_documents_to_personal_workspaces(apps, schema_editor):
    Document = apps.get_model("document_app", "Document")
    Workspace = apps.get_model("auth_app", "Workspace")
    Membership = apps.get_model("auth_app", "Membership")
    for user_id in Document.objects.order_by().values_list("user_id", flat=True).distinct().iterator():
        workspace = Workspace.objects.filter(
            owner_id=user_id, is_personal=True
        ).first()
        if workspace is None:
            user = apps.get_model("auth_app", "UserProfile").objects.get(pk=user_id)
            name = f"{user.first_name} {user.last_name}".strip() or user.email
            workspace = Workspace.objects.create(
                owner_id=user_id,
                name=f"{name[:100]}'s workspace",
                is_personal=True,
            )
        Membership.objects.get_or_create(
            workspace_id=workspace.pk,
            user_id=user_id,
            defaults={"role": "owner"},
        )
        Document.objects.filter(user_id=user_id).update(workspace_id=workspace.pk)


class Migration(migrations.Migration):

    dependencies = [
        ("auth_app", "0004_personal_workspaces"),
        ("document_app", "0005_document_text"),
    ]

    operations = [
        migrations.AddField(
            model_name="document",
            name="workspace",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="documents",
                to="auth_app.workspace",
            ),
        ),
        migrations.RunPython(
            assign_documents_to_personal_workspaces,
            migrations.RunPython.noop,
        ),
    ]
