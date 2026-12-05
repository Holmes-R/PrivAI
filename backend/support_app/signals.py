from django.db.models.signals import post_save
from django.dispatch import receiver
from knowledge_app.models import KnowledgeDocument, DocumentRevision
from .services import trigger_impact_review

@receiver(post_save, sender=KnowledgeDocument)
def handle_document_approval(sender, instance, created, **kwargs):
    if not created and instance.approval_status == KnowledgeDocument.APPROVAL_APPROVED:
        # Simple trigger: in production, verify revision change.
        pass 
