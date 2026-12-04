"""
PrivAI B2B SaaS Platform - Core App Configuration
"""
from django.apps import AppConfig


class CoreAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core_app'
    verbose_name = 'Core - Organizations & Users'
