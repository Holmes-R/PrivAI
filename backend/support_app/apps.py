"""
PrivAI B2B SaaS Platform - Support App Configuration
"""
from django.apps import AppConfig


class SupportAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'support_app'
    def ready(self):
        import support_app.signals  # noqa
