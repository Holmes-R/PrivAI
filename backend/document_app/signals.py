from django.db.models.signals import post_delete
from django.dispatch import receiver

from .tasks import queue_cleanup
from .models import Document, RevisionWork


@receiver(post_delete, sender=Document)
def record_cleanup(sender, instance, **kwargs):
    queue_cleanup(RevisionWork.objects.filter(document_id=instance.pk))
