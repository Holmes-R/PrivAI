from django.db import models, transaction
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin


class UserManager(BaseUserManager):
    @transaction.atomic
    def create_user(self,email,password=None,**extra_fields):
        if not email:
            raise ValueError("User must have an email address")
        email = self.normalize_email(email)
        user = self.model(email=email,**extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        from .workspaces import personal_workspace
        personal_workspace(user)
        return user
    
    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self.create_user(email, password, **extra_fields)
    

# Create your models here.
class UserProfile(AbstractBaseUser, PermissionsMixin):
    id = models.AutoField(primary_key=True)
    email = models.EmailField(unique=True)
    first_name = models.CharField(max_length=30)
    last_name = models.CharField(max_length=30)
    date_joined = models.DateTimeField(auto_now_add=True)

    # Django auth Flags 
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    
    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['first_name', 'last_name']

    def __str__(self):
        return self.email
    
    def get_full_name(self):
        return f'{self.first_name} {self.last_name}'.strip()
    
    def get_short_name(self):
        return self.first_name


class Workspace(models.Model):
    """A tenant boundary for documents, members, and generation policy."""

    name = models.CharField(max_length=120)
    owner = models.ForeignKey(
        UserProfile, on_delete=models.CASCADE, related_name="owned_workspaces"
    )
    is_personal = models.BooleanField(default=False)
    cloud_generation_allowed = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "workspaces"
        ordering = ["is_personal", "name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner"],
                condition=models.Q(is_personal=True),
                name="one_personal_workspace_per_owner",
            )
        ]

    def __str__(self):
        return self.name


class Membership(models.Model):
    ROLE_OWNER = "owner"
    ROLE_EDITOR = "editor"
    ROLE_VIEWER = "viewer"
    ROLE_CHOICES = [
        (ROLE_OWNER, "Owner"),
        (ROLE_EDITOR, "Editor"),
        (ROLE_VIEWER, "Viewer"),
    ]

    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="memberships"
    )
    user = models.ForeignKey(
        UserProfile, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=ROLE_VIEWER)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "workspace_memberships"
        ordering = ["workspace_id", "user_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user"], name="one_membership_per_workspace_user"
            )
        ]

    def __str__(self):
        return f"{self.user.email} in {self.workspace.name} as {self.role}"


class WorkspaceInvitation(models.Model):
    """A single-use invitation that grants a role once the email matches."""

    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="invitations"
    )
    email = models.EmailField()
    role = models.CharField(
        max_length=10, choices=Membership.ROLE_CHOICES, default=Membership.ROLE_VIEWER
    )
    token = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        UserProfile, on_delete=models.CASCADE, related_name="sent_invitations"
    )
    accepted_by = models.ForeignKey(
        UserProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accepted_invitations",
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "workspace_invitations"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "email"],
                condition=models.Q(accepted_at__isnull=True),
                name="one_open_invitation_per_workspace_email",
            )
        ]

    def __str__(self):
        return f"{self.email} invited to {self.workspace.name} as {self.role}"


class OIDCIdentity(models.Model):
    """A verified external identity, keyed only by issuer and subject."""

    issuer = models.CharField(max_length=255)
    subject = models.CharField(max_length=255)
    entra_oid = models.UUIDField(null=True, editable=False)
    user = models.ForeignKey(
        UserProfile, on_delete=models.CASCADE, related_name="oidc_identities"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "oidc_identities"
        constraints = [
            models.UniqueConstraint(
                fields=["issuer", "subject"], name="one_user_per_oidc_identity"
            ),
            models.UniqueConstraint(
                fields=["user", "issuer"], name="one_identity_per_user_issuer"
            ),
        ]

    def __str__(self):
        return f"{self.issuer}#{self.subject}"
