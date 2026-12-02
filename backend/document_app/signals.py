from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .lifecycle import cleanup_document
from .models import Document, RevisionWork


@receiver(post_delete, sender=Document)
def record_cleanup(sender, instance, **kwargs):
    doc_id = instance.pk
    RevisionWork.objects.filter(document_id=doc_id).update(cleanup=True, payload=None)
    transaction.on_commit(lambda: cleanup_document(doc_id))
