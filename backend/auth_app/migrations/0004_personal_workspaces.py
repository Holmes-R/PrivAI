from django.db import migrations


def create_personal_workspaces(apps, schema_editor):
    User = apps.get_model("auth_app", "UserProfile")
    Workspace = apps.get_model("auth_app", "Workspace")
    Membership = apps.get_model("auth_app", "Membership")
    for user in User.objects.all().iterator():
        if Workspace.objects.filter(owner_id=user.pk, is_personal=True).exists():
            continue
        name = f"{user.first_name} {user.last_name}".strip() or user.email
        workspace = Workspace.objects.create(
            owner_id=user.pk,
            name=f"{name[:100]}'s workspace",
            is_personal=True,
        )
        Membership.objects.get_or_create(
            workspace_id=workspace.pk,
            user_id=user.pk,
            defaults={"role": "owner"},
        )


def remove_personal_workspaces(apps, schema_editor):
    Workspace = apps.get_model("auth_app", "Workspace")
    Workspace.objects.filter(is_personal=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("auth_app", "0003_workspace_membership_oidcidentity_and_more"),
    ]

    operations = [
        migrations.RunPython(create_personal_workspaces, remove_personal_workspaces),
    ]
