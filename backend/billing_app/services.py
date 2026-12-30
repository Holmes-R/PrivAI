"""Billing service for Stripe subscriptions and quota management.

Quota-consuming operations follow a reserve/settle/release lifecycle:

* ``reserve_quota`` locks the tenant, verifies the subscription state and
  atomically checks current ``UsageRecord`` usage plus outstanding
  ``QuotaReservation`` rows before creating a reservation.
* ``settle_quota`` consumes a reservation once and records the settled amount
  against the tenant's usage.
* ``release_quota`` returns an unused reservation without changing usage.
* ``recover_expired_reservations`` returns abandoned reservations to capacity.

Subscription policy:
* ``active``: allowed, subject to ``PlanLimits``.
* ``trial``: allowed until ``trial_end`` (or ``current_period_end`` when no
  explicit trial end exists), subject to ``PlanLimits``.
* ``past_due``: denied for new quota-consuming operations.
* Missing, ``canceled``, ``incomplete`` or other unknown statuses: denied for
  new quota-consuming operations. Reads are unaffected.

All mutations are idempotent where a caller may retry after a timeout:
reservations may be retried with the same reference, settling an already
settled reservation is a no-op, releasing an already released or settled
reservation is a no-op, and expiration recovery only changes stale reserved
rows.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core_app.errors import ApiError
from core_app.models import Membership, Organization

from .models import (
    PlanLimits,
    QuotaReservation,
    Subscription,
    UsageRecord,
)

DEFAULT_RESERVATION_TIMEOUT_MINUTES = 30

_RESOURCE_CONFIG = {
    QuotaReservation.RESOURCE_DOCUMENT: (
        UsageRecord.METRIC_DOCUMENTS,
        'max_documents',
    ),
    QuotaReservation.RESOURCE_STORAGE: (
        UsageRecord.METRIC_STORAGE_BYTES,
        'max_storage_bytes',
    ),
    QuotaReservation.RESOURCE_GENERATION: (
        UsageRecord.METRIC_GENERATIONS,
        'monthly_generation_allowance',
    ),
    QuotaReservation.RESOURCE_SEAT: (
        UsageRecord.METRIC_ACTIVE_AGENTS,
        'max_agent_seats',
    ),
}


class QuotaError(ApiError):
    """A stable, client-safe quota or subscription failure."""

    def __init__(self, code, detail, status_code=402):
        super().__init__(code, detail, status_code=status_code)


class QuotaExceeded(QuotaError):
    """The organization has no remaining capacity for the requested amount."""


def _pk(value):
    return getattr(value, 'pk', value)


def _lock_organization(organization):
    return Organization.objects.select_for_update().get(pk=_pk(organization))


def _normalize_reference_id(reference_id):
    if reference_id is None:
        return None
    if isinstance(reference_id, uuid.UUID):
        return reference_id
    try:
        return uuid.UUID(str(reference_id))
    except (AttributeError, TypeError, ValueError) as exc:
        raise QuotaError(
            'validation_error', 'The reservation reference id is not valid.',
            status_code=400,
        ) from exc


def _resource_config(resource_type):
    config = _RESOURCE_CONFIG.get(resource_type)
    if config is None:
        raise QuotaError(
            'validation_error', 'Unknown quota resource type.',
            status_code=400,
        )
    return config


def _validate_amount(amount):
    if isinstance(amount, bool):
        raise QuotaError(
            'validation_error', 'Quota amount must be a positive integer.',
            status_code=400,
        )
    try:
        amount = int(amount)
    except (TypeError, ValueError) as exc:
        raise QuotaError(
            'validation_error', 'Quota amount must be a positive integer.',
            status_code=400,
        ) from exc
    if amount <= 0:
        raise QuotaError(
            'validation_error', 'Quota amount must be a positive integer.',
            status_code=400,
        )
    return amount


def _subscription_for_update(organization, now):
    subscription = (
        Subscription.objects.select_for_update()
        .filter(organization_id=organization.pk)
        .first()
    )
    if subscription is None:
        raise QuotaError(
            'subscription_missing',
            'An active subscription is required for this operation.',
        )

    status = subscription.status
    if status == Subscription.STATUS_ACTIVE:
        pass
    elif status == Subscription.STATUS_TRIAL:
        expires_at = subscription.trial_end or subscription.current_period_end
        if expires_at is not None and expires_at <= now:
            raise QuotaError(
                'trial_expired',
                'The trial period has ended. Upgrade to continue.',
            )
    elif status == Subscription.STATUS_PAST_DUE:
        raise QuotaError(
            'subscription_past_due',
            'The subscription is past due. Update billing to continue.',
        )
    else:
        raise QuotaError(
            'subscription_inactive',
            'The subscription is not active.',
        )

    limits = PlanLimits.objects.filter(subscription=subscription).first()
    if limits is None:
        raise QuotaError(
            'plan_limits_missing',
            'The subscription does not have plan limits configured.',
        )
    return subscription, limits


def _generation_period(subscription):
    return (
        subscription.current_period_start.date(),
        subscription.current_period_end.date(),
    )


def _live_usage(organization, metric):
    """Return the authoritative live count for snapshot metrics.

    ``generations`` is a period counter and has no live table count. The other
    metrics reconcile the daily ``UsageRecord`` against the actual tenant rows
    so pre-existing resources and rows updated outside quota workflows cannot
    be hidden from enforcement.
    """
    from knowledge_app.models import DocumentRevision, KnowledgeDocument

    organization_id = _pk(organization)
    if metric == UsageRecord.METRIC_DOCUMENTS:
        return (
            KnowledgeDocument.objects.filter(organization_id=organization_id)
            .exclude(approval_status=KnowledgeDocument.APPROVAL_ARCHIVED)
            .count()
        )
    if metric == UsageRecord.METRIC_STORAGE_BYTES:
        return (
            DocumentRevision.objects.filter(
                document__organization_id=organization_id
            ).aggregate(total=Sum('file_size_bytes'))['total']
            or 0
        )
    if metric == UsageRecord.METRIC_ACTIVE_AGENTS:
        return Membership.objects.filter(
            organization_id=organization_id
        ).count()
    return None


def _record_value(organization, metric, now):
    today = now.date()
    latest = (
        UsageRecord.objects.filter(
            organization_id=_pk(organization),
            metric=metric,
            record_date__lte=today,
        )
        .order_by('-record_date', '-created_at')
        .first()
    )
    return latest.value if latest else 0


def _current_usage(organization, metric, subscription, now):
    """Return current usage from ``UsageRecord`` and live resource state.

    ``generations`` is a monthly counter accumulated across the current billing
    period. The other metrics are current snapshots stored on the latest daily
    record, reconciled upward against live rows for the tenant.
    """
    today = now.date()
    records = UsageRecord.objects.filter(
        organization_id=organization.pk,
        metric=metric,
    )
    if metric == UsageRecord.METRIC_GENERATIONS:
        period_start, period_end = _generation_period(subscription)
        total = records.filter(
            record_date__gte=period_start,
            record_date__lte=min(period_end, today),
        ).aggregate(total=Sum('value'))['total']
        return total or 0
    recorded = _record_value(organization, metric, now)
    live = _live_usage(organization, metric)
    if live is None:
        return recorded
    return max(recorded, live)


def _outstanding_reservations(organization, resource_type):
    amount = QuotaReservation.objects.filter(
        organization_id=organization.pk,
        resource_type=resource_type,
        status=QuotaReservation.STATUS_RESERVED,
    ).aggregate(total=Sum('amount_reserved'))['total']
    return amount or 0


def _record_usage(organization, metric, amount, now):
    """Apply a signed delta to the tenant's daily usage records.

    Generation usage is additive within the billing period (each day's row is
    that day's increment). The other metrics are snapshots, so today's row is
    updated from the most recent snapshot value and reconciled upward against
    the live resource count.
    """
    if amount == 0:
        live = _live_usage(organization, metric)
        if live is None:
            return None
        amount = 0

    today = now.date()
    if metric == UsageRecord.METRIC_GENERATIONS:
        record = (
            UsageRecord.objects.select_for_update()
            .filter(
                organization_id=organization.pk,
                metric=metric,
                record_date=today,
            )
            .first()
        )
        if record is None:
            return UsageRecord.objects.create(
                organization_id=organization.pk,
                record_date=today,
                metric=metric,
                value=max(0, amount),
            )
        record.value = max(0, record.value + amount)
        record.save(update_fields=['value'])
        return record

    record = (
        UsageRecord.objects.select_for_update()
        .filter(
            organization_id=organization.pk,
            metric=metric,
            record_date=today,
        )
        .first()
    )
    live = _live_usage(organization, metric)
    if record is not None:
        value = max(0, record.value + amount)
        if live is not None:
            value = max(value, live)
        record.value = value
        record.save(update_fields=['value'])
        return record

    latest = (
        UsageRecord.objects.filter(
            organization_id=organization.pk,
            metric=metric,
            record_date__lte=today,
        )
        .order_by('-record_date', '-created_at')
        .first()
    )
    baseline = latest.value if latest else 0
    value = max(0, baseline + amount)
    if live is not None:
        value = max(value, live)
    return UsageRecord.objects.create(
        organization_id=organization.pk,
        record_date=today,
        metric=metric,
        value=value,
    )


def record_usage_delta(organization, metric, delta):
    """Adjust a usage metric outside a reservation lifecycle (e.g. seat removal)."""
    with transaction.atomic():
        locked = _lock_organization(organization)
        return _record_usage(locked, metric, int(delta), timezone.now())


def _expire_reservations_for_org(organization_id, cutoff):
    return QuotaReservation.objects.filter(
        organization_id=organization_id,
        status=QuotaReservation.STATUS_RESERVED,
        created_at__lte=cutoff,
    ).update(
        status=QuotaReservation.STATUS_RELEASED,
        amount_used=0,
    )


def _reservation_timeout():
    return timedelta(
        minutes=getattr(
            settings,
            'QUOTA_RESERVATION_TIMEOUT_MINUTES',
            DEFAULT_RESERVATION_TIMEOUT_MINUTES,
        )
    )


def reserve_quota(
    organization,
    resource_type,
    amount,
    reference_type=None,
    reference_id=None,
):
    """Atomically reserve quota for a resource.

    Retrying with the same ``reference_type`` and ``reference_id`` returns the
    existing reserved or settled reservation instead of reserving twice.
    """
    metric, limit_field = _resource_config(resource_type)
    amount = _validate_amount(amount)
    reference_id = _normalize_reference_id(reference_id)

    with transaction.atomic():
        locked_org = _lock_organization(organization)
        now = timezone.now()
        cutoff = now - _reservation_timeout()
        _expire_reservations_for_org(locked_org.pk, cutoff)

        if reference_id is not None:
            existing = (
                QuotaReservation.objects.select_for_update()
                .filter(
                    organization_id=locked_org.pk,
                    resource_type=resource_type,
                    reference_type=reference_type,
                    reference_id=reference_id,
                    status__in=[
                        QuotaReservation.STATUS_RESERVED,
                        QuotaReservation.STATUS_SETTLED,
                    ],
                )
                .first()
            )
            if existing is not None:
                if existing.amount_reserved != amount:
                    raise QuotaError(
                        'reservation_conflict',
                        'A different reservation already uses this reference.',
                        status_code=409,
                    )
                return existing

        subscription, limits = _subscription_for_update(locked_org, now)
        limit = getattr(limits, limit_field)
        used = _current_usage(locked_org, metric, subscription, now)
        outstanding = _outstanding_reservations(locked_org, resource_type)
        if used + outstanding + amount > limit:
            raise QuotaExceeded(
                'quota_exceeded',
                'The organization has reached its plan limit for this resource.',
            )

        return QuotaReservation.objects.create(
            organization=locked_org,
            resource_type=resource_type,
            amount_reserved=amount,
            reference_type=reference_type,
            reference_id=reference_id,
        )


def settle_quota(reservation_id, amount_used):
    """Settle an atomic quota reservation exactly once.

    A retry after a committed settle returns the same reservation without
    incrementing usage a second time. Settling a released reservation is a
    conflict.
    """
    pk = _pk(reservation_id)
    now = timezone.now()
    if isinstance(amount_used, bool):
        raise QuotaError(
            'validation_error', 'Settled usage must be a non-negative integer.',
            status_code=400,
        )
    try:
        amount_used = int(amount_used)
    except (TypeError, ValueError) as exc:
        raise QuotaError(
            'validation_error', 'Settled usage must be a non-negative integer.',
            status_code=400,
        ) from exc
    if amount_used < 0:
        raise QuotaError(
            'validation_error', 'Settled usage must be a non-negative integer.',
            status_code=400,
        )

    with transaction.atomic():
        organization_id = (
            QuotaReservation.objects.filter(pk=pk)
            .values_list('organization_id', flat=True)
            .first()
        )
        if organization_id is None:
            raise QuotaError(
                'reservation_not_found', 'Quota reservation not found.',
                status_code=404,
            )
        locked_org = _lock_organization(organization_id)
        reservation = QuotaReservation.objects.select_for_update().get(pk=pk)
        if reservation.status == QuotaReservation.STATUS_SETTLED:
            return reservation
        if reservation.status == QuotaReservation.STATUS_RELEASED:
            raise QuotaError(
                'reservation_released',
                'This quota reservation was already released.',
                status_code=409,
            )
        if amount_used > reservation.amount_reserved:
            raise QuotaError(
                'validation_error',
                'Settled usage cannot exceed the reserved amount.',
                status_code=400,
            )

        metric, _ = _resource_config(reservation.resource_type)
        reservation.amount_used = amount_used
        reservation.status = QuotaReservation.STATUS_SETTLED
        reservation.settled_at = now
        reservation.save(
            update_fields=['amount_used', 'status', 'settled_at']
        )
        _record_usage(locked_org, metric, amount_used, now)
        return reservation


def release_quota(reservation_id):
    """Release an unused reservation. Already released/settled rows are unchanged."""
    pk = _pk(reservation_id)
    with transaction.atomic():
        organization_id = (
            QuotaReservation.objects.filter(pk=pk)
            .values_list('organization_id', flat=True)
            .first()
        )
        if organization_id is None:
            raise QuotaError(
                'reservation_not_found', 'Quota reservation not found.',
                status_code=404,
            )
        _lock_organization(organization_id)
        reservation = QuotaReservation.objects.select_for_update().get(pk=pk)
        if reservation.status in (
            QuotaReservation.STATUS_RELEASED,
            QuotaReservation.STATUS_SETTLED,
        ):
            return reservation
        reservation.status = QuotaReservation.STATUS_RELEASED
        reservation.amount_used = 0
        reservation.save(update_fields=['status', 'amount_used'])
        return reservation


def recover_expired_reservations(now=None, organization=None):
    """Release stale reserved rows. Returns the number released.

    Safe to retry: only rows still ``reserved`` and older than the timeout are
    modified, and organizations are locked while reclaiming capacity.
    """
    now = now or timezone.now()
    cutoff = now - _reservation_timeout()
    queryset = QuotaReservation.objects.filter(
        status=QuotaReservation.STATUS_RESERVED,
        created_at__lte=cutoff,
    )
    if organization is not None:
        queryset = queryset.filter(organization_id=_pk(organization))
    organization_ids = list(
        queryset.values_list('organization_id', flat=True).distinct()
    )
    released = 0
    for organization_id in organization_ids:
        with transaction.atomic():
            _lock_organization(organization_id)
            released += _expire_reservations_for_org(organization_id, cutoff)
    return released


def release_expired_reservations(now=None, organization=None):
    """Compatibility alias for :func:`recover_expired_reservations`."""
    return recover_expired_reservations(now=now, organization=organization)


def expire_reservations(now=None, organization=None):
    """Compatibility alias for :func:`recover_expired_reservations`."""
    return recover_expired_reservations(now=now, organization=organization)


def reservations_for_reference(
    organization,
    resource_type,
    reference_type,
    reference_id,
):
    """Return the active reserved or settled rows for a reference."""
    normalized = _normalize_reference_id(reference_id)
    if normalized is None:
        return QuotaReservation.objects.none()
    return QuotaReservation.objects.filter(
        organization_id=_pk(organization),
        resource_type=resource_type,
        reference_type=reference_type,
        reference_id=normalized,
        status__in=[
            QuotaReservation.STATUS_RESERVED,
            QuotaReservation.STATUS_SETTLED,
        ],
    )


def release_reference(
    organization,
    resource_type,
    reference_type,
    reference_id,
):
    """Release any still-reserved row for a reference.

    Settled rows are left untouched. Returns the number released.
    """
    released = 0
    for reservation in reservations_for_reference(
        organization, resource_type, reference_type, reference_id
    ):
        if reservation.status == QuotaReservation.STATUS_RESERVED:
            release_quota(reservation.pk)
            released += 1
    return released


def reserve_document_reservations(
    organization,
    document_id,
    *,
    is_new_document,
    storage_bytes=0,
    storage_reference_type='knowledge_document',
    storage_reference_id=None,
    document_reference_type='knowledge_document',
):
    """Reserve document and/or storage quota as one all-or-nothing step.

    Returns the created or reused reservations. On failure every reservation
    made by this call is released before the error is re-raised.
    """
    reservations = []
    try:
        if is_new_document:
            reservations.append(
                reserve_quota(
                    organization,
                    QuotaReservation.RESOURCE_DOCUMENT,
                    1,
                    reference_type=document_reference_type,
                    reference_id=document_id,
                )
            )
        if storage_bytes:
            reservations.append(
                reserve_quota(
                    organization,
                    QuotaReservation.RESOURCE_STORAGE,
                    storage_bytes,
                    reference_type=storage_reference_type,
                    reference_id=storage_reference_id or document_id,
                )
            )
        return reservations
    except Exception:
        release_quotas(reservations)
        raise


def settle_quotas(reservations, amounts=None):
    """Settle reservations in order, using reserved amounts by default."""
    settled = []
    amounts = amounts or {}
    for reservation in reservations:
        amount = amounts.get(reservation.pk, reservation.amount_reserved)
        settled.append(settle_quota(reservation.pk, amount))
    return settled


def release_quotas(reservations):
    """Release reservations, leaving settled or already released rows intact."""
    released = []
    for reservation in reservations:
        released.append(release_quota(reservation.pk))
    return released
