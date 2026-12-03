from django.db import models
from django.conf import settings


class ChatHistory(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chat_history"
    )
    document = models.ForeignKey(
        "document_app.Document", on_delete=models.CASCADE, related_name="chat_history"
    )
    question = models.TextField()
    answer = models.TextField()
    sources = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "chat_history"
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.user.email} - {self.document.title} - {self.question[:50]}"


class GlobalQuestion(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    question = models.TextField()
    sources = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class QualityReport(models.Model):
    document = models.ForeignKey("document_app.Document", on_delete=models.CASCADE)
    global_question = models.ForeignKey(
        GlobalQuestion, null=True, on_delete=models.CASCADE
    )
    history = models.ForeignKey(
        ChatHistory, null=True, on_delete=models.CASCADE, related_name="reports"
    )
    revision = models.PositiveIntegerField()
    chunk_id = models.CharField(max_length=255)
    reason = models.CharField(max_length=500)
    resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(history__isnull=False, global_question__isnull=True)
                | models.Q(history__isnull=True, global_question__isnull=False),
                name="report_has_one_question",
            )
        ]

    @property
    def question(self):
        return (self.history if self.history_id else self.global_question).question

    @classmethod
    def reviewable(cls, user):
        from document_app.access import accessible_documents

        return (
            cls.objects.filter(document__in=accessible_documents(user))
            .filter(
                models.Q(document__user=user)
                | models.Q(
                    document__workspace__memberships__user=user,
                    document__workspace__memberships__role="owner",
                )
            )
            .distinct()
        )
