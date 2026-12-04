"""Role hierarchy and authorization helpers for the B2B product."""

from rest_framework.permissions import BasePermission

from .errors import ApiError, PERMISSION_DENIED
from .models import Membership

# Higher rank implies every lower-ranked capability.
ROLE_RANK = {
    Membership.ROLE_SUPPORT_AGENT: 10,
    Membership.ROLE_KNOWLEDGE_MANAGER: 20,
    Membership.ROLE_ADMINISTRATOR: 30,
    Membership.ROLE_OWNER: 40,
}


def role_rank(role):
    return ROLE_RANK.get(role, 0)


def has_min_role(membership, min_role):
    if membership is None:
        return False
    return role_rank(membership.role) >= role_rank(min_role)


def require_role(user, organization, min_role):
    """Return the membership or raise a stable 403."""
    membership = Membership.objects.filter(
        user=user, organization=organization
    ).first()
    if membership is None:
        raise ApiError(PERMISSION_DENIED, 'You are not a member of this organization.', 403)
    if not has_min_role(membership, min_role):
        raise ApiError(
            PERMISSION_DENIED,
            'Your role does not permit this action.',
            403,
        )
    return membership


def organization_ids_for(user):
    """Organization ids the user can access; used to scope every query."""
    return Membership.objects.filter(user=user).values_list(
        'organization_id', flat=True
    )


class IsVerified(BasePermission):
    """Authenticated and email-verified."""

    message = 'Email verification is required.'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.email_verified_at)


class IsOrganizationMember(BasePermission):
    """Requires a membership in the organization resolved by the view.

    The view must expose ``get_organization()`` returning an Organization.
    """

    message = 'You are not a member of this organization.'

    def has_permission(self, request, view):
        organization = view.get_organization()
        return Membership.objects.filter(
            user=request.user, organization=organization
        ).exists()


class MinRolePermission(BasePermission):
    """Factory-style permission requiring a minimum role in the view org."""

    min_role = Membership.ROLE_SUPPORT_AGENT

    def has_permission(self, request, view):
        organization = view.get_organization()
        membership = Membership.objects.filter(
            user=request.user, organization=organization
        ).first()
        return has_min_role(membership, self.min_role)


def min_role_permission(role):
    return type(
        f'MinRole{role.title().replace("_", "")}',
        (MinRolePermission,),
        {'min_role': role},
    )
