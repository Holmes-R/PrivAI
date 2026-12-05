from django.db import transaction
from .models import ChangeImpactReview, ChangeImpactItem, KnowledgeDocument

def trigger_impact_review(document, old_revision, new_revision):
    """Trigger an impact review for source document changes."""
    with transaction.atomic():
        review = ChangeImpactReview.objects.create(
            organization=document.organization,
            document=document,
            old_revision=old_revision,
            new_revision=new_revision,
        )
        # In a full implementation, this would identify affected 
        # SavedAnswers and Macros via dependency tables.
        # For this stage, we focus on the review lifecycle.
        return review
