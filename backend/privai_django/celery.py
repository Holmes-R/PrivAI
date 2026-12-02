import os
from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "privai_django.settings")
app = Celery("privai")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
