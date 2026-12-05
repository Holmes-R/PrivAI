"""URL routes for the product catalog and knowledge metadata API."""

from django.urls import path

from . import views

app_name = 'knowledge'

urlpatterns = [
    # Products and releases
    path(
        'organizations/<uuid:org_id>/products/',
        views.ProductListCreateView.as_view(),
        name='product-list',
    ),
    path(
        'organizations/<uuid:org_id>/products/<uuid:product_id>/',
        views.ProductDetailView.as_view(),
        name='product-detail',
    ),
    path(
        'organizations/<uuid:org_id>/products/<uuid:product_id>/releases/',
        views.ReleaseListCreateView.as_view(),
        name='release-list',
    ),
    path(
        'organizations/<uuid:org_id>/products/<uuid:product_id>/releases/'
        '<uuid:release_id>/',
        views.ReleaseDetailView.as_view(),
        name='release-detail',
    ),
    # Subscription plans
    path(
        'organizations/<uuid:org_id>/subscription-plans/',
        views.SubscriptionPlanListCreateView.as_view(),
        name='subscription-plan-list',
    ),
    path(
        'organizations/<uuid:org_id>/subscription-plans/<uuid:plan_id>/',
        views.SubscriptionPlanDetailView.as_view(),
        name='subscription-plan-detail',
    ),
    # Deployment types
    path(
        'organizations/<uuid:org_id>/deployment-types/',
        views.DeploymentTypeListCreateView.as_view(),
        name='deployment-type-list',
    ),
    path(
        'organizations/<uuid:org_id>/deployment-types/'
        '<uuid:deployment_type_id>/',
        views.DeploymentTypeDetailView.as_view(),
        name='deployment-type-detail',
    ),
    # Customer accounts and environments
    path(
        'organizations/<uuid:org_id>/customers/',
        views.CustomerAccountListCreateView.as_view(),
        name='customer-list',
    ),
    path(
        'organizations/<uuid:org_id>/customers/<uuid:customer_id>/',
        views.CustomerAccountDetailView.as_view(),
        name='customer-detail',
    ),
    path(
        'organizations/<uuid:org_id>/customers/<uuid:customer_id>/'
        'environments/',
        views.CustomerEnvironmentListCreateView.as_view(),
        name='environment-list',
    ),
    path(
        'organizations/<uuid:org_id>/customers/<uuid:customer_id>/'
        'environments/<uuid:environment_id>/',
        views.CustomerEnvironmentDetailView.as_view(),
        name='environment-detail',
    ),
    # Knowledge documents
    path(
        'organizations/<uuid:org_id>/knowledge/',
        views.KnowledgeDocumentListCreateView.as_view(),
        name='document-list',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/',
        views.KnowledgeDocumentDetailView.as_view(),
        name='document-detail',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/submit/',
        views.KnowledgeDocumentSubmitView.as_view(),
        name='document-submit',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/approve/',
        views.KnowledgeDocumentApproveView.as_view(),
        name='document-approve',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/reject/',
        views.KnowledgeDocumentRejectView.as_view(),
        name='document-reject',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/archive/',
        views.KnowledgeDocumentArchiveView.as_view(),
        name='document-archive',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/revisions/',
        views.KnowledgeDocumentRevisionListView.as_view(),
        name='document-revision-list',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/revisions/'
        '<int:revision>/',
        views.KnowledgeDocumentRevisionDetailView.as_view(),
        name='document-revision-detail',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/releases/',
        views.KnowledgeDocumentReleaseListCreateView.as_view(),
        name='document-release-list',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/releases/'
        '<uuid:rule_id>/',
        views.KnowledgeDocumentReleaseDetailView.as_view(),
        name='document-release-detail',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/customers/',
        views.KnowledgeCustomerRestrictionListCreateView.as_view(),
        name='document-customer-list',
    ),
    path(
        'organizations/<uuid:org_id>/knowledge/<uuid:document_id>/customers/'
        '<uuid:restriction_id>/',
        views.KnowledgeCustomerRestrictionDetailView.as_view(),
        name='document-customer-detail',
    ),
]
