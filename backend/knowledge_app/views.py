"""API views for the product catalog and knowledge metadata."""

from __future__ import annotations

from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_app.errors import (
    CONFLICT,
    VALIDATION_ERROR,
    ApiError,
)
from core_app.models import Membership
from core_app.permissions import require_role
from core_app.tenancy import organization_for_member
from jobs_app.models import Job

from . import retrieval, services
from .ingestion import uploads
from .ingestion.validation import InvalidUpload
from .models import (
    CustomerAccount,
    CustomerEnvironment,
    DeploymentType,
    DocumentRevision,
    KnowledgeCustomerRestriction,
    KnowledgeDocument,
    KnowledgeDocumentRelease,
    Product,
    Release,
    SubscriptionPlan,
)
from .serializers import (
    CustomerAccountSerializer,
    CustomerEnvironmentSerializer,
    DeploymentTypeSerializer,
    DocumentRevisionSerializer,
    KnowledgeCustomerRestrictionSerializer,
    KnowledgeDocumentReleaseSerializer,
    KnowledgeDocumentSerializer,
    KnowledgeSearchQuerySerializer,
    ProductSerializer,
    ReleaseSerializer,
    SubscriptionPlanSerializer,
)
SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')


class OrganizationScopedMixin:
    """Resolve the tenant and enforce a write role before validation."""

    permission_classes = (IsAuthenticated,)
    write_role = Membership.ROLE_KNOWLEDGE_MANAGER

    def get_organization(self):
        if not hasattr(self, '_organization'):
            self._organization, self._membership = organization_for_member(
                self.request, self.kwargs['org_id']
            )
        return self._organization

    def get_membership(self):
        self.get_organization()
        return self._membership

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method not in SAFE_METHODS:
            require_role(
                request.user, self.get_organization(), self.write_role
            )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['organization'] = self.get_organization()
        return context


class ProtectedDeleteMixin:
    """Turn a protected foreign-key delete into a stable 409 response."""

    delete_conflict_detail = 'This item is in use and cannot be deleted.'

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            raise ApiError(CONFLICT, self.delete_conflict_detail, 409)


# ---------------------------------------------------------------------------
# Products and releases
# ---------------------------------------------------------------------------

class ProductListCreateView(
    OrganizationScopedMixin, generics.ListCreateAPIView
):
    serializer_class = ProductSerializer

    def get_queryset(self):
        return Product.objects.filter(
            organization=self.get_organization()
        ).order_by('name')

    def perform_create(self, serializer):
        serializer.save(organization=self.get_organization())


class ProductDetailView(
    ProtectedDeleteMixin,
    OrganizationScopedMixin,
    generics.RetrieveUpdateDestroyAPIView,
):
    serializer_class = ProductSerializer
    lookup_url_kwarg = 'product_id'
    delete_conflict_detail = (
        'This product is used by a customer environment and cannot be deleted.'
    )

    def get_queryset(self):
        return Product.objects.filter(organization=self.get_organization())


class ProductScopedMixin(OrganizationScopedMixin):
    def get_product(self):
        if not hasattr(self, '_product'):
            self._product = get_object_or_404(
                Product,
                pk=self.kwargs['product_id'],
                organization=self.get_organization(),
            )
        return self._product

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['product'] = self.get_product()
        return context


class ReleaseListCreateView(
    ProductScopedMixin, generics.ListCreateAPIView
):
    serializer_class = ReleaseSerializer

    def get_queryset(self):
        return Release.objects.filter(
            product=self.get_product()
        ).order_by('release_order')

    def perform_create(self, serializer):
        serializer.save(product=self.get_product())


class ReleaseDetailView(
    ProtectedDeleteMixin,
    ProductScopedMixin,
    generics.RetrieveUpdateDestroyAPIView,
):
    serializer_class = ReleaseSerializer
    lookup_url_kwarg = 'release_id'
    delete_conflict_detail = (
        'This release is used by a customer environment and cannot be deleted.'
    )

    def get_queryset(self):
        return Release.objects.filter(product=self.get_product())


# ---------------------------------------------------------------------------
# Subscription plans and deployment types
# ---------------------------------------------------------------------------

class SubscriptionPlanListCreateView(
    OrganizationScopedMixin, generics.ListCreateAPIView
):
    serializer_class = SubscriptionPlanSerializer

    def get_queryset(self):
        return SubscriptionPlan.objects.filter(
            organization=self.get_organization()
        ).order_by('name')

    def perform_create(self, serializer):
        serializer.save(organization=self.get_organization())


class SubscriptionPlanDetailView(
    OrganizationScopedMixin, generics.RetrieveUpdateDestroyAPIView
):
    serializer_class = SubscriptionPlanSerializer
    lookup_url_kwarg = 'plan_id'

    def get_queryset(self):
        return SubscriptionPlan.objects.filter(
            organization=self.get_organization()
        )


class DeploymentTypeListCreateView(
    OrganizationScopedMixin, generics.ListCreateAPIView
):
    serializer_class = DeploymentTypeSerializer

    def get_queryset(self):
        return DeploymentType.objects.filter(
            organization=self.get_organization()
        ).order_by('name')

    def perform_create(self, serializer):
        serializer.save(organization=self.get_organization())


class DeploymentTypeDetailView(
    OrganizationScopedMixin, generics.RetrieveUpdateDestroyAPIView
):
    serializer_class = DeploymentTypeSerializer
    lookup_url_kwarg = 'deployment_type_id'

    def get_queryset(self):
        return DeploymentType.objects.filter(
            organization=self.get_organization()
        )


# ---------------------------------------------------------------------------
# Customer accounts and environments
# ---------------------------------------------------------------------------

class CustomerAccountListCreateView(
    OrganizationScopedMixin, generics.ListCreateAPIView
):
    serializer_class = CustomerAccountSerializer
    write_role = Membership.ROLE_SUPPORT_AGENT

    def get_queryset(self):
        return CustomerAccount.objects.filter(
            organization=self.get_organization()
        ).order_by('name')

    def perform_create(self, serializer):
        serializer.save(organization=self.get_organization())


class CustomerAccountDetailView(
    OrganizationScopedMixin, generics.RetrieveUpdateDestroyAPIView
):
    serializer_class = CustomerAccountSerializer
    write_role = Membership.ROLE_SUPPORT_AGENT
    lookup_url_kwarg = 'customer_id'

    def get_queryset(self):
        return CustomerAccount.objects.filter(
            organization=self.get_organization()
        )


class CustomerScopedMixin(OrganizationScopedMixin):
    def get_customer(self):
        if not hasattr(self, '_customer'):
            self._customer = get_object_or_404(
                CustomerAccount,
                pk=self.kwargs['customer_id'],
                organization=self.get_organization(),
            )
        return self._customer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['customer_account'] = self.get_customer()
        return context


class CustomerEnvironmentListCreateView(
    CustomerScopedMixin, generics.ListCreateAPIView
):
    serializer_class = CustomerEnvironmentSerializer
    write_role = Membership.ROLE_SUPPORT_AGENT

    def get_queryset(self):
        return CustomerEnvironment.objects.filter(
            customer_account=self.get_customer()
        ).order_by('name')

    def perform_create(self, serializer):
        environment = serializer.save(customer_account=self.get_customer())
        services.set_primary_environment(self.get_customer(), environment)


class CustomerEnvironmentDetailView(
    CustomerScopedMixin, generics.RetrieveUpdateDestroyAPIView
):
    serializer_class = CustomerEnvironmentSerializer
    write_role = Membership.ROLE_SUPPORT_AGENT
    lookup_url_kwarg = 'environment_id'

    def get_queryset(self):
        return CustomerEnvironment.objects.filter(
            customer_account=self.get_customer()
        )

    def perform_update(self, serializer):
        environment = serializer.save()
        services.set_primary_environment(
            environment.customer_account, environment
        )


# ---------------------------------------------------------------------------
# Knowledge documents
# ---------------------------------------------------------------------------

class KnowledgeDocumentListCreateView(
    OrganizationScopedMixin, generics.ListCreateAPIView
):
    serializer_class = KnowledgeDocumentSerializer
    write_role = Membership.ROLE_SUPPORT_AGENT

    def get_queryset(self):
        queryset = KnowledgeDocument.objects.filter(
            organization=self.get_organization()
        ).select_related('organization', 'owner')
        approval_status = self.request.query_params.get('approval_status')
        if approval_status:
            queryset = queryset.filter(approval_status=approval_status)
        classification = self.request.query_params.get('classification')
        if classification:
            queryset = queryset.filter(classification=classification)
        search = (self.request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(title__icontains=search)
        return queryset.order_by('-created_at')


class KnowledgeDocumentDetailView(
    OrganizationScopedMixin, generics.RetrieveUpdateDestroyAPIView
):
    serializer_class = KnowledgeDocumentSerializer
    write_role = Membership.ROLE_SUPPORT_AGENT
    lookup_url_kwarg = 'document_id'

    def get_queryset(self):
        return KnowledgeDocument.objects.filter(
            organization=self.get_organization()
        ).select_related('organization', 'owner')

    def update(self, request, *args, **kwargs):
        document = self.get_object()
        if document.approval_status == KnowledgeDocument.APPROVAL_APPROVED:
            require_role(
                request.user,
                self.get_organization(),
                Membership.ROLE_KNOWLEDGE_MANAGER,
            )
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        require_role(
            request.user,
            self.get_organization(),
            Membership.ROLE_KNOWLEDGE_MANAGER,
        )
        document = self.get_object()
        services.archive_document(document)
        return Response(status=status.HTTP_204_NO_CONTENT)


class KnowledgeDocumentActionView(OrganizationScopedMixin, APIView):

    def post(self, request, org_id, document_id):
        document = get_object_or_404(
            KnowledgeDocument,
            pk=document_id,
            organization=self.get_organization(),
        )
        self.perform_action(document, request.user)
        return Response(
            KnowledgeDocumentSerializer(
                document,
                context={
                    'request': request,
                    'organization': self.get_organization(),
                },
            ).data
        )


class KnowledgeDocumentSubmitView(KnowledgeDocumentActionView):
    write_role = Membership.ROLE_SUPPORT_AGENT

    def perform_action(self, document, user):
        services.submit_for_review(document)


class KnowledgeDocumentApproveView(KnowledgeDocumentActionView):
    def perform_action(self, document, user):
        services.approve_document(document, user)


class KnowledgeDocumentRejectView(KnowledgeDocumentActionView):
    def perform_action(self, document, user):
        services.reject_document(document)


class KnowledgeDocumentArchiveView(KnowledgeDocumentActionView):
    def perform_action(self, document, user):
        services.archive_document(document)


class DocumentScopedMixin(OrganizationScopedMixin):
    def get_document(self):
        if not hasattr(self, '_document'):
            self._document = get_object_or_404(
                KnowledgeDocument,
                pk=self.kwargs['document_id'],
                organization=self.get_organization(),
            )
        return self._document

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['document'] = self.get_document()
        return context


class KnowledgeSearchView(OrganizationScopedMixin, APIView):
    """Shared hybrid evidence search for the team or a customer context."""

    def get(self, request, org_id):
        organization = self.get_organization()
        serializer = KnowledgeSearchQuerySerializer(
            data=request.query_params,
            context={'organization': organization},
        )
        serializer.is_valid(raise_exception=True)
        params = serializer.validated_data
        if params.get('diagnostics'):
            require_role(
                request.user,
                organization,
                Membership.ROLE_KNOWLEDGE_MANAGER,
            )
        result = retrieval.search_knowledge(
            organization,
            params['q'],
            release=params.get('release'),
            customer_account=params.get('customer'),
            customer_visible_only=params.get('audience') == 'customer',
            limit=params.get('limit'),
            include_diagnostics=params.get('diagnostics', False),
        )
        payload = {
            'query': result.query,
            'count': len(result.evidence),
            'results': [item.as_dict() for item in result.evidence],
        }
        if result.diagnostics is not None:
            payload['diagnostics'] = result.diagnostics
        return Response(payload)


def _document_response(document, request, organization, *, status_code):
    return Response(
        KnowledgeDocumentSerializer(
            document,
            context={'request': request, 'organization': organization},
        ).data,
        status=status_code,
    )


class KnowledgeDocumentUploadView(OrganizationScopedMixin, APIView):
    """Multipart upload of a new document or a replacement revision."""

    write_role = Membership.ROLE_SUPPORT_AGENT
    parser_classes = (MultiPartParser, FormParser)

    def post(self, request, org_id):
        upload = request.FILES.get('file')
        if upload is None:
            raise ApiError(VALIDATION_ERROR, 'A file is required.', 400)
        organization = self.get_organization()
        classification = request.data.get(
            'classification', KnowledgeDocument.CLASSIFICATION_INTERNAL
        )
        if classification not in dict(KnowledgeDocument.CLASSIFICATION_CHOICES):
            raise ApiError(
                VALIDATION_ERROR,
                'The classification is not valid.',
                400,
            )
        declared_type = request.data.get('file_type') or None
        idempotency_key = (request.headers.get('Idempotency-Key') or '').strip()
        if idempotency_key:
            existing = Job.objects.filter(
                organization=organization,
                job_type=Job.TYPE_INGEST_DOCUMENT,
                dedupe_key=f'upload:{idempotency_key}',
            ).first()
            if existing:
                document = KnowledgeDocument.objects.filter(
                    pk=existing.payload.get('document_id'),
                    organization=organization,
                ).first()
                if document is not None:
                    return _document_response(
                        document,
                        request,
                        organization,
                        status_code=status.HTTP_200_OK,
                    )
        try:
            document, revision = uploads.create_uploaded_document(
                organization,
                request.user,
                upload,
                title=request.data.get('title', ''),
                classification=classification,
                declared_type=declared_type,
                dedupe_key=(
                    f'upload:{idempotency_key}' if idempotency_key else None
                ),
            )
        except InvalidUpload as error:
            raise ApiError(VALIDATION_ERROR, error.message, 400)
        return _document_response(
            document, request, organization, status_code=status.HTTP_201_CREATED
        )


class KnowledgeDocumentRevisionUploadView(KnowledgeDocumentUploadView):
    """Multipart replacement revision for an existing document."""

    def post(self, request, org_id, document_id):
        upload = request.FILES.get('file')
        if upload is None:
            raise ApiError(VALIDATION_ERROR, 'A file is required.', 400)
        document = get_object_or_404(
            KnowledgeDocument,
            pk=document_id,
            organization=self.get_organization(),
        )
        try:
            document, _ = uploads.add_uploaded_revision(
                document,
                upload,
                declared_type=request.data.get('file_type') or None,
            )
        except InvalidUpload as error:
            raise ApiError(VALIDATION_ERROR, error.message, 400)
        return _document_response(
            document,
            request,
            self.get_organization(),
            status_code=status.HTTP_201_CREATED,
        )


class KnowledgeDocumentReprocessView(DocumentScopedMixin, APIView):
    write_role = Membership.ROLE_SUPPORT_AGENT

    def post(self, request, org_id, document_id):
        document = self.get_document()
        try:
            uploads.reprocess_document(document)
        except InvalidUpload as error:
            raise ApiError(CONFLICT, error.message, 409)
        document.refresh_from_db()
        return _document_response(
            document,
            request,
            self.get_organization(),
            status_code=status.HTTP_200_OK,
        )


class KnowledgeDocumentStatusView(DocumentScopedMixin, APIView):
    def get(self, request, org_id, document_id):
        document = self.get_document()
        revision = document.revisions.order_by('-revision').first()
        job = (
            Job.objects.filter(
                organization=self.get_organization(),
                job_type=Job.TYPE_INGEST_DOCUMENT,
                payload__document_id=str(document.id),
            )
            .order_by('-created_at')
            .first()
        )
        return Response(
            {
                'document_id': str(document.id),
                'processing_status': document.processing_status,
                'processing_error': document.processing_error,
                'revision': document.revision,
                'active_revision': document.active_revision,
                'revision_status': revision.status if revision else None,
                'revision_error': revision.error_message if revision else '',
                'job': (
                    {
                        'id': str(job.id),
                        'status': job.status,
                        'attempts': job.attempts,
                        'max_attempts': job.max_attempts,
                        'progress_percent': job.progress_percent,
                        'progress_message': job.progress_message,
                        'error_message': job.error_message,
                    }
                    if job
                    else None
                ),
            }
        )


class KnowledgeDocumentPurgeView(DocumentScopedMixin, APIView):
    """Permanently delete a document; cleanup work survives the row."""

    def delete(self, request, org_id, document_id):
        require_role(
            request.user,
            self.get_organization(),
            Membership.ROLE_KNOWLEDGE_MANAGER,
        )
        document = self.get_document()
        organization = document.organization
        was_archived = (
            document.approval_status == KnowledgeDocument.APPROVAL_ARCHIVED
        )
        stored_bytes = sum(
            document.revisions.values_list('file_size_bytes', flat=True)
        )
        document.delete()
        from billing_app import services as billing_services
        from billing_app.models import UsageRecord

        if stored_bytes:
            billing_services.record_usage_delta(
                organization,
                UsageRecord.METRIC_STORAGE_BYTES,
                -stored_bytes,
            )
        if not was_archived:
            billing_services.record_usage_delta(
                organization, UsageRecord.METRIC_DOCUMENTS, -1
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class KnowledgeDocumentReleaseListCreateView(
    DocumentScopedMixin, generics.ListCreateAPIView
):
    serializer_class = KnowledgeDocumentReleaseSerializer

    def get_queryset(self):
        return KnowledgeDocumentRelease.objects.filter(
            document=self.get_document()
        ).select_related(
            'release',
            'applies_from_release',
            'applies_to_release',
        )

    def perform_create(self, serializer):
        serializer.save(document=self.get_document())


class KnowledgeDocumentReleaseDetailView(
    DocumentScopedMixin, generics.RetrieveUpdateDestroyAPIView
):
    serializer_class = KnowledgeDocumentReleaseSerializer
    lookup_url_kwarg = 'rule_id'

    def get_queryset(self):
        return KnowledgeDocumentRelease.objects.filter(
            document=self.get_document()
        )


class KnowledgeCustomerRestrictionListCreateView(
    DocumentScopedMixin, generics.ListCreateAPIView
):
    serializer_class = KnowledgeCustomerRestrictionSerializer

    def get_queryset(self):
        return KnowledgeCustomerRestriction.objects.filter(
            document=self.get_document()
        ).select_related('customer_account')

    def perform_create(self, serializer):
        serializer.save(document=self.get_document())


class KnowledgeCustomerRestrictionDetailView(
    DocumentScopedMixin, generics.DestroyAPIView
):
    serializer_class = KnowledgeCustomerRestrictionSerializer
    lookup_url_kwarg = 'restriction_id'

    def get_queryset(self):
        return KnowledgeCustomerRestriction.objects.filter(
            document=self.get_document()
        )


class KnowledgeDocumentRevisionListView(
    DocumentScopedMixin, generics.ListAPIView
):
    """Read-only revision history, newest first."""

    serializer_class = DocumentRevisionSerializer

    def get_queryset(self):
        return DocumentRevision.objects.filter(
            document=self.get_document()
        ).order_by('-revision')


class KnowledgeDocumentRevisionDetailView(
    DocumentScopedMixin, generics.RetrieveAPIView
):
    serializer_class = DocumentRevisionSerializer

    def get_object(self):
        return get_object_or_404(
            DocumentRevision,
            document=self.get_document(),
            revision=self.kwargs['revision'],
        )
