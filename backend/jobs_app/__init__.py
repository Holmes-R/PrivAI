"""
PrivAI B2B SaaS Platform - Jobs App Configuration
"""
from django.apps import AppConfig


class JobsAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'jobs_app'
    verbose_name = 'Background Jobs & Operations'
