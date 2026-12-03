from django.contrib import admin

from .models import ChatHistory


@admin.register(ChatHistory)
class ChatHistoryAdmin(admin.ModelAdmin):
    def get_queryset(self, request):
        return super().get_queryset(request).filter(document__sharepoint_item__isnull=True)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "document":
            from document_app.models import Document
            kwargs["queryset"] = Document.objects.filter(sharepoint_item__isnull=True)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
