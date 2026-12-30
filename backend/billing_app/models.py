"""
PrivAI B2B SaaS Platform - Billing App

Handles:
- Stripe subscriptions
- Plan limits and quotas
- Usage tracking and metering
- Webhook event processing
"""

import uuid
from django.db import models
from django.utils import timezone

from core_app.models import Organization, User


class Subscription(models.Model):
    """Organization's Stripe subscription."""
    
    STATUS_TRIAL = 'trial'
    STATUS_ACTIVE = 'active'
    STATUS_PAST_DUE = 'past_due'
    STATUS_CANCELED = 'canceled'
    STATUS_INCOMPLETE = 'incomplete'
    
    STATUS_CHOICES = [
        (STATUS_TRIAL, 'Trial'),
        (STATUS_ACTIVE, 'Active'),
        (STATUS_PAST_DUE, 'Past Due'),
        (STATUS_CANCELED, 'Canceled'),
        (STATUS_INCOMPLETE, 'Incomplete'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.OneToOneField(
        Organization,
        on_delete=models.CASCADE,
        related_name='subscription'
    )
    stripe_subscription_id = models.CharField(max_length=100, unique=True)
    stripe_price_id = models.CharField(max_length=100)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    current_period_start = models.DateTimeField()
    current_period_end = models.DateTimeField()
    cancel_at_period_end = models.BooleanField(default=False)
    trial_end = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'subscriptions'
    
    def __str__(self):
        return f'{self.organization.name} subscription'


class PlanLimits(models.Model):
    """Plan limits for an organization's subscription."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subscription = models.OneToOneField(
        Subscription,
        on_delete=models.CASCADE,
        related_name='limits'
    )
    max_agent_seats = models.PositiveIntegerField()
    max_storage_bytes = models.BigIntegerField()
    max_documents = models.PositiveIntegerField()
    monthly_generation_allowance = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'plan_limits'
        verbose_name_plural = 'Plan limits'
    
    def __str__(self):
        return f'Limits for {self.subscription.organization.name}'


class UsageRecord(models.Model):
    """Daily usage record for an organization."""
    
    METRIC_ACTIVE_AGENTS = 'active_agents'
    METRIC_STORAGE_BYTES = 'storage_bytes'
    METRIC_DOCUMENTS = 'documents'
    METRIC_GENERATIONS = 'generations'
    
    METRIC_CHOICES = [
        (METRIC_ACTIVE_AGENTS, 'Active Agents'),
        (METRIC_STORAGE_BYTES, 'Storage Bytes'),
        (METRIC_DOCUMENTS, 'Documents'),
        (METRIC_GENERATIONS, 'Generations'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='usage_records'
    )
    record_date = models.DateField()
    metric = models.CharField(max_length=60, choices=METRIC_CHOICES)
    value = models.BigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'usage_records'
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'record_date', 'metric'],
                name='unique_usage_per_org_date_metric'
            )
        ]
        indexes = [
            models.Index(
                fields=['organization', 'record_date'],
                name='usage_org_date_idx'
            ),
        ]
    
    def __str__(self):
        return f'{self.organization.name} {self.metric} on {self.record_date}'


class GenerationUsage(models.Model):
    """Individual generation usage for cost tracking."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='generation_usage'
    )
    draft = models.ForeignKey(
        'support_app.Draft',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='usage_records'
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='generation_usage'
    )
    tokens_input = models.PositiveIntegerField()
    tokens_output = models.PositiveIntegerField()
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6)
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'generation_usage'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['organization', 'created_at'],
                name='gen_usage_org_created_idx'
            ),
        ]
    
    def __str__(self):
        return f'{self.organization.name} generation ${self.cost_usd}'


class QuotaReservation(models.Model):
    """Atomic quota reservation to prevent overage."""
    
    RESOURCE_GENERATION = 'generation'
    RESOURCE_STORAGE = 'storage'
    RESOURCE_DOCUMENT = 'document'
    RESOURCE_SEAT = 'seat'
    
    RESOURCE_CHOICES = [
        (RESOURCE_GENERATION, 'Generation'),
        (RESOURCE_STORAGE, 'Storage'),
        (RESOURCE_DOCUMENT, 'Document'),
        (RESOURCE_SEAT, 'Seat'),
    ]
    
    STATUS_RESERVED = 'reserved'
    STATUS_SETTLED = 'settled'
    STATUS_RELEASED = 'released'
    
    STATUS_CHOICES = [
        (STATUS_RESERVED, 'Reserved'),
        (STATUS_SETTLED, 'Settled'),
        (STATUS_RELEASED, 'Released'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='quota_reservations'
    )
    resource_type = models.CharField(max_length=20, choices=RESOURCE_CHOICES)
    amount_reserved = models.BigIntegerField()
    amount_used = models.BigIntegerField(default=0)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_RESERVED
    )
    reference_type = models.CharField(max_length=60, null=True, blank=True)
    reference_id = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    settled_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        db_table = 'quota_reservations'
        indexes = [
            models.Index(
                fields=['organization', 'status', 'created_at'],
                name='quota_org_status_created_idx'
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    'organization',
                    'resource_type',
                    'reference_type',
                    'reference_id',
                ],
                condition=models.Q(
                    reference_id__isnull=False,
                    status__in=['reserved', 'settled'],
                ),
                name='quota_unique_active_reference',
            ),
        ]
    
    def __str__(self):
        return f'{self.organization.name} {self.resource_type} reservation'


class StripeWebhookEvent(models.Model):
    """Processed Stripe webhook event."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    stripe_event_id = models.CharField(max_length=100, unique=True)
    event_type = models.CharField(max_length=100)
    payload = models.JSONField()
    processed = models.BooleanField(default=False)
    processed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'stripe_webhook_events'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['processed', 'created_at'],
                name='webhook_processed_created_idx'
            ),
        ]
    
    def __str__(self):
        return f'{self.event_type} ({self.stripe_event_id})'
