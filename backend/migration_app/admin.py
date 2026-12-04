"""Read-only admin views for migration bookkeeping and archives.

Migration data is operational and historical: staff can inspect it, but nobody
edits or deletes it through the admin. Archived legacy text is never used for
retrieval or generation.
"""

from django.contrib import admin

from .models import (
    LegacyConversation,
    LegacyQualityReport,
    LegacyRecordMap,
    MigrationRun,
)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MigrationRun)
class MigrationRunAdmin(ReadOnlyAdmin):
    list_display = (
        'id', 'mode', 'status', 'source_alias', 'started_at', 'finished_at'
    )
    list_filter = ('mode', 'status', 'source_alias')
    readonly_fields = [field.name for field in MigrationRun._meta.fields]


@admin.register(LegacyRecordMap)
class LegacyRecordMapAdmin(ReadOnlyAdmin):
    list_display = (
        'source_alias', 'entity_type', 'legacy_id', 'new_id', 'updated_at'
    )
    list_filter = ('source_alias', 'entity_type')
    search_fields = ('legacy_id', 'new_id')
    readonly_fields = [field.name for field in LegacyRecordMap._meta.fields]


@admin.register(LegacyConversation)
class LegacyConversationAdmin(ReadOnlyAdmin):
    list_display = (
        'source_alias', 'source_kind', 'legacy_source_id', 'organization',
        'needs_review', 'citation_status', 'legacy_created_at',
    )
    list_filter = ('source_alias', 'source_kind', 'needs_review')
    search_fields = ('legacy_source_id',)
    readonly_fields = [
        field.name for field in LegacyConversation._meta.fields
    ]


@admin.register(LegacyQualityReport)
class LegacyQualityReportAdmin(ReadOnlyAdmin):
    list_display = (
        'source_alias', 'legacy_source_id', 'organization', 'resolved',
        'needs_review', 'legacy_created_at',
    )
    list_filter = ('source_alias', 'resolved', 'needs_review')
    search_fields = ('legacy_source_id',)
    readonly_fields = [
        field.name for field in LegacyQualityReport._meta.fields
    ]
