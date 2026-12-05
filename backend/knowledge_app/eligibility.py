"""Single source of truth for knowledge eligibility.

Retrieval, drafting and the document API must all agree on which documents may
ground an answer. A document is eligible only when it is approved, has a
published revision, has not expired, belongs to an active organization, and
matches the requested release and customer context.

Release rules:

- No rows: the document is not release-scoped and applies everywhere.
- Any ``is_universal`` row: applies to every release.
- Exact ``release`` row: applies to that release.
- Interval row: applies when the requested release's ``release_order`` falls
  between ``applies_from_release`` and ``applies_to_release`` (inclusive) and
  the interval belongs to the same product.

Customer rules:

- No restriction rows: shared with the whole organization.
- One or more rows: only the named customer accounts may use the document.
  Internal retrieval without a customer context excludes it.
"""

from __future__ import annotations

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from .models import (
    KnowledgeCustomerRestriction,
    KnowledgeDocument,
    KnowledgeDocumentRelease,
)


def eligible_documents(
    organization,
    *,
    release=None,
    customer_account=None,
    customer_visible_only=False,
    now=None,
):
    """Return a queryset of documents eligible for the given context."""
    now = now or timezone.now()
    queryset = KnowledgeDocument.objects.filter(
        organization=organization,
        organization__is_active=True,
        approval_status=KnowledgeDocument.APPROVAL_APPROVED,
        active_revision__isnull=False,
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))

    if customer_visible_only:
        queryset = queryset.filter(
            classification=KnowledgeDocument.CLASSIFICATION_CUSTOMER
        )

    rows = KnowledgeDocumentRelease.objects.filter(document=OuterRef('pk'))
    universal = rows.filter(is_universal=True)
    if release is None:
        queryset = queryset.annotate(
            has_release_rows=Exists(rows),
            has_universal=Exists(universal),
        ).filter(Q(has_release_rows=False) | Q(has_universal=True))
    else:
        exact = rows.filter(release_id=release.id)
        interval = rows.filter(
            applies_from_release__product_id=release.product_id,
            applies_from_release__release_order__lte=release.release_order,
        ).filter(
            Q(applies_to_release__isnull=True)
            | Q(
                applies_to_release__product_id=release.product_id,
                applies_to_release__release_order__gte=release.release_order,
            )
        )
        queryset = queryset.annotate(
            has_release_rows=Exists(rows),
            has_exact_release=Exists(exact),
            has_universal=Exists(universal),
            has_interval=Exists(interval),
        ).filter(
            Q(has_release_rows=False)
            | Q(has_exact_release=True)
            | Q(has_universal=True)
            | Q(has_interval=True)
        )

    restrictions = KnowledgeCustomerRestriction.objects.filter(
        document=OuterRef('pk')
    )
    queryset = queryset.annotate(has_customer_restrictions=Exists(restrictions))
    if customer_account is None:
        queryset = queryset.filter(has_customer_restrictions=False)
    else:
        allowed = restrictions.filter(customer_account=customer_account)
        queryset = queryset.annotate(
            customer_allowed=Exists(allowed)
        ).filter(
            Q(has_customer_restrictions=False) | Q(customer_allowed=True)
        )

    return queryset


def document_is_eligible(
    document,
    *,
    release=None,
    customer_account=None,
    customer_visible_only=False,
    now=None,
):
    """Check one document against the same rules as ``eligible_documents``."""
    if document is None or document.pk is None:
        return False
    return eligible_documents(
        document.organization,
        release=release,
        customer_account=customer_account,
        customer_visible_only=customer_visible_only,
        now=now,
    ).filter(pk=document.pk).exists()


def document_applies_to_release(document, release):
    """Pure-Python release check for already-loaded documents."""
    rows = list(document.releases.all())
    if not rows:
        return True
    if any(row.is_universal for row in rows):
        return True
    if release is None:
        return False
    for row in rows:
        if row.release_id == release.id:
            return True
        start = row.applies_from_release
        if start is None:
            continue
        if start.product_id != release.product_id:
            continue
        if release.release_order < start.release_order:
            continue
        end = row.applies_to_release
        if end is None:
            return True
        if (
            end.product_id == release.product_id
            and release.release_order <= end.release_order
        ):
            return True
    return False


def document_allowed_for_customer(document, customer_account):
    """Pure-Python customer restriction check for loaded documents."""
    restrictions = list(document.customer_restrictions.all())
    if not restrictions:
        return True
    if customer_account is None:
        return False
    return any(
        restriction.customer_account_id == customer_account.id
        for restriction in restrictions
    )
