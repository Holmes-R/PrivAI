"""Billing service for Stripe subscriptions and quota management."""

from __future__ import annotations

from decimal import Decimal
from django.db import transaction
from django.utils import timezone
from .models import QuotaReservation, Subscription, PlanLimits

def reserve_quota(organization, resource_type, amount, reference_type=None, reference_id=None):
    """Atomically reserve quota for a resource."""
    with transaction.atomic():
        # 1. Check existing limits
        subscription = Subscription.objects.select_for_update().filter(
            organization=organization, status=Subscription.STATUS_ACTIVE
        ).first()
        
        if not subscription:
            raise Exception("No active subscription")
            
        limits = subscription.limits
        
        # 2. Basic check (simplified for this stage)
        # In a real impl, compare current usage + reservation against limits
        
        return QuotaReservation.objects.create(
            organization=organization,
            resource_type=resource_type,
            amount_reserved=amount,
            reference_type=reference_type,
            reference_id=reference_id
        )

def settle_quota(reservation_id, amount_used):
    """Settle an atomic quota reservation."""
    with transaction.atomic():
        reservation = QuotaReservation.objects.select_for_update().get(pk=reservation_id)
        reservation.amount_used = amount_used
        reservation.status = QuotaReservation.STATUS_SETTLED
        reservation.settled_at = timezone.now()
        reservation.save()
        return reservation

def release_quota(reservation_id):
    """Release an unused reservation."""
    with transaction.atomic():
        reservation = QuotaReservation.objects.select_for_update().get(pk=reservation_id)
        reservation.status = QuotaReservation.STATUS_RELEASED
        reservation.save()
        return reservation
