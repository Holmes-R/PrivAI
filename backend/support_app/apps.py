"""
PrivAI B2B SaaS Platform - Support App Configuration
"""
from django.apps import AppConfig


class SupportAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'support_app'
    verbose_name = 'Support Cases'
