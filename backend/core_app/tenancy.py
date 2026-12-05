"""Tenant resolution helpers shared by API modules."""

from django.shortcuts import get_object_or_404

from .errors import NOT_FOUND, ApiError
from .models import Membership, Organization


def organization_for_member(request, org_id):
    """Return ``(organization, membership)`` or raise a non-disclosing 404.

    Every organization-scoped view resolves its tenant through this helper so a
    non-member cannot distinguish a missing organization from one they cannot
    access.
    """
    organization = get_object_or_404(Organization, pk=org_id)
    membership = Membership.objects.filter(
        user=request.user, organization=organization
    ).first()
    if membership is None:
        raise ApiError(NOT_FOUND, 'Organization not found.', 404)
    return organization, membership
