"""Workspace membership and policy helpers shared by all entry points."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import Membership, Workspace, WorkspaceInvitation

ROLE_RANK = {
    Membership.ROLE_VIEWER: 1,
    Membership.ROLE_EDITOR: 2,
    Membership.ROLE_OWNER: 3,
}

INVITATION_TTL = timedelta(days=7)


def personal_workspace(user) -> Workspace:
    """Return the user's personal workspace, creating it idempotently."""
    workspace, _ = Workspace.objects.get_or_create(
        owner=user,
        is_personal=True,
        defaults={"name": f"{user.email[:95]}'s workspace"},
    )
    Membership.objects.get_or_create(
        workspace=workspace, user=user, defaults={"role": "owner"}
    )
    return workspace


def role_for(user, workspace) -> str | None:
    """Return the user's current role, or ``None`` when access was revoked."""
    if not user or not getattr(user, "is_authenticated", False):
        return None
    membership = (
        Membership.objects.filter(workspace=workspace, user=user).only("role").first()
    )
    if membership is not None:
        return membership.role
    return None


def has_role(user, workspace, minimum: str) -> bool:
    role = role_for(user, workspace)
    return bool(role) and ROLE_RANK[role] >= ROLE_RANK[minimum]


def can_edit(user, workspace) -> bool:
    return has_role(user, workspace, Membership.ROLE_EDITOR)


def can_manage(user, workspace) -> bool:
    return has_role(user, workspace, Membership.ROLE_OWNER)


def effective_cloud_allowed(workspaces) -> bool:
    """The deployment flag AND every applicable workspace policy."""
    if not settings.ALLOW_CLOUD_GENERATION:
        return False
    return all(workspace.cloud_generation_allowed for workspace in workspaces)


def invite_member(workspace, email, role, invited_by):
    """Create or refresh a single-use invitation for an email address."""
    email = email.strip().lower()
    if role == Membership.ROLE_OWNER:
        raise ValueError("Invite as editor or viewer; promote after they join.")
    if Membership.objects.filter(workspace=workspace, user__email__iexact=email).exists():
        raise ValueError("That person is already a member.")
    token = secrets.token_urlsafe(32)
    WorkspaceInvitation.objects.update_or_create(
        workspace=workspace,
        email=email,
        accepted_at__isnull=True,
        defaults={
            "role": role,
            "invited_by": invited_by,
            "token": hashlib.sha256(token.encode()).hexdigest(),
            "expires_at": timezone.now() + INVITATION_TTL,
        },
    )
    return token


def accept_invitation(user, token):
    """Accept an invitation only when the signed-in email matches."""
    invitation = (
        WorkspaceInvitation.objects.select_for_update()
        .filter(
            token=hashlib.sha256(token.encode()).hexdigest(), accepted_at__isnull=True
        )
        .first()
    )
    if invitation is None:
        raise ValueError("This invitation is no longer valid.")
    if invitation.expires_at <= timezone.now():
        raise ValueError("This invitation has expired.")
    if invitation.email.lower() != user.email.lower():
        raise ValueError("Sign in with the email address that was invited.")
    membership, _ = Membership.objects.update_or_create(
        workspace=invitation.workspace,
        user=user,
        defaults={"role": invitation.role},
    )
    invitation.accepted_by = user
    invitation.accepted_at = timezone.now()
    invitation.save(update_fields=["accepted_by", "accepted_at"])
    return membership


def set_member_role(workspace, membership, role):
    """Change a role while keeping at least one owner in the workspace."""
    if membership.role == Membership.ROLE_OWNER and role != Membership.ROLE_OWNER:
        if workspace.memberships.filter(role=Membership.ROLE_OWNER).count() <= 1:
            raise ValueError("A workspace must keep at least one owner.")
    membership.role = role
    membership.save(update_fields=["role", "updated_at"])
    return membership


def remove_member(workspace, membership):
    """Revoke a membership, preserving at least one owner."""
    if membership.role == Membership.ROLE_OWNER:
        if workspace.memberships.filter(role=Membership.ROLE_OWNER).count() <= 1:
            raise ValueError("A workspace must keep at least one owner.")
    membership.delete()
