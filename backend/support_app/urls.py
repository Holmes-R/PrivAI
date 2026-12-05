"""URL routes for support cases, drafts and reusable answers."""

from django.urls import path

from . import views

app_name = 'support'

urlpatterns = [
    path(
        'organizations/<uuid:org_id>/cases/',
        views.CaseListCreateView.as_view(),
        name='case-list',
    ),
    path(
        'organizations/<uuid:org_id>/cases/<uuid:case_id>/',
        views.CaseDetailView.as_view(),
        name='case-detail',
    ),
    path(
        'organizations/<uuid:org_id>/cases/<uuid:case_id>/messages/',
        views.CaseMessageListCreateView.as_view(),
        name='case-message-list',
    ),
    path(
        'organizations/<uuid:org_id>/cases/<uuid:case_id>/drafts/',
        views.CaseDraftListCreateView.as_view(),
        name='case-draft-list',
    ),
    path(
        'organizations/<uuid:org_id>/cases/<uuid:case_id>/drafts/'
        '<uuid:draft_id>/',
        views.DraftDetailView.as_view(),
        name='draft-detail',
    ),
    path(
        'organizations/<uuid:org_id>/cases/<uuid:case_id>/drafts/'
        '<uuid:draft_id>/feedback/',
        views.DraftFeedbackCreateView.as_view(),
        name='draft-feedback',
    ),
    path(
        'organizations/<uuid:org_id>/cases/<uuid:case_id>/drafts/'
        '<uuid:draft_id>/export/',
        views.DraftExportView.as_view(),
        name='draft-export',
    ),
    path(
        'organizations/<uuid:org_id>/saved-answers/',
        views.SavedAnswerListCreateView.as_view(),
        name='saved-answer-list',
    ),
    path(
        'organizations/<uuid:org_id>/saved-answers/<uuid:pk>/',
        views.SavedAnswerDetailView.as_view(),
        name='saved-answer-detail',
    ),
    path(
        'organizations/<uuid:org_id>/macros/',
        views.MacroListCreateView.as_view(),
        name='macro-list',
    ),
    path(
        'organizations/<uuid:org_id>/macros/<uuid:pk>/',
        views.MacroDetailView.as_view(),
        name='macro-detail',
    ),
    path(
        'organizations/<uuid:org_id>/change-impact/',
        views.ChangeImpactReviewListView.as_view(),
        name='change-impact-list',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge-gaps/',
        views.KnowledgeGapListView.as_view(),
        name='knowledge-gap-list',
    ),
]
