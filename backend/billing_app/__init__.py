"""
PrivAI B2B SaaS Platform - Billing App Configuration
"""
from django.apps import AppConfig


class BillingAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'billing_app'
    verbose_name = 'Billing & Usage'
