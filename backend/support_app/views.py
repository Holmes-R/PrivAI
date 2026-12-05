"""API views for support cases, drafting and reusable answers."""

from __future__ import annotations

import uuid

from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_app.errors import ApiError, CONFLICT
from core_app.models import Membership
from core_app.permissions import require_role
from core_app.tenancy import organization_for_member

from . import generation
from .models import (
    AgentFeedback,
    CaseMessage,
    ChangeImpactReview,
    Draft,
    DraftCitation,
    DraftClaim,
    KnowledgeGap,
    Macro,
    SavedAnswer,
    SupportCase,
)
from .serializers import (
    AgentFeedbackSerializer,
    CaseMessageSerializer,
    ChangeImpactReviewSerializer,
    DraftEditSerializer,
    DraftGenerateSerializer,
    DraftSerializer,
    KnowledgeGapSerializer,
    MacroCreateSerializer,
    MacroSerializer,
    ReusableReviewSerializer,
    SavedAnswerCreateSerializer,
    SavedAnswerSerializer,
    SupportCaseSerializer,
)
SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')


class OrganizationScopedMixin:
    permission_classes = (IsAuthenticated,)
    write_role = Membership.ROLE_SUPPORT_AGENT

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


class CaseScopedMixin(OrganizationScopedMixin):
    def get_case(self):
        if not hasattr(self, '_case'):
            self._case = get_object_or_404(
                SupportCase.objects.select_related(
                    'customer_account', 'customer_environment__release',
                    'customer_environment__product', 'agent',
                ),
                pk=self.kwargs['case_id'],
                organization=self.get_organization(),
            )
        return self._case

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['case'] = self.get_case()
        return context


class CaseListCreateView(OrganizationScopedMixin, generics.ListCreateAPIView):
    serializer_class = SupportCaseSerializer

    def get_queryset(self):
        queryset = (
            SupportCase.objects.filter(organization=self.get_organization())
            .select_related('customer_account', 'customer_environment', 'agent')
            .annotate(message_count=Count('messages'))
        )
        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        customer = self.request.query_params.get('customer')
        if customer:
            queryset = queryset.filter(customer_account_id=customer)
        if self.request.query_params.get('mine') in ('1', 'true', 'yes'):
            queryset = queryset.filter(agent=self.request.user)
        search = (self.request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(title__icontains=search)
        return queryset.order_by('-updated_at')

    def perform_create(self, serializer):
        serializer.save(
            organization=self.get_organization(), agent=self.request.user
        )


class CaseDetailView(CaseScopedMixin, generics.RetrieveUpdateAPIView):
    serializer_class = SupportCaseSerializer

    def get_queryset(self):
        return SupportCase.objects.filter(organization=self.get_organization())

    def get_object(self):
        return self.get_case()


class CaseMessageListCreateView(
    CaseScopedMixin, generics.ListCreateAPIView
):
    serializer_class = CaseMessageSerializer

    def get_queryset(self):
        return CaseMessage.objects.filter(case=self.get_case()).select_related(
            'author'
        )

    def perform_create(self, serializer):
        serializer.save(case=self.get_case(), author=self.request.user)


class CaseDraftListCreateView(CaseScopedMixin, generics.ListCreateAPIView):
    serializer_class = DraftSerializer

    def get_queryset(self):
        return Draft.objects.filter(case=self.get_case()).select_related(
            'created_by'
        )

    def create(self, request, *args, **kwargs):
        serializer = DraftGenerateSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        idempotency_key = (
            request.headers.get('Idempotency-Key')
            or data.get('idempotency_key')
        )
        if idempotency_key:
            idempotency_key = idempotency_key.strip()
            if not idempotency_key or len(idempotency_key) > 64:
                raise ApiError(
                    'validation_error',
                    'The idempotency key must be 1-64 characters.',
                    400,
                )
            conflict = Draft.objects.filter(
                idempotency_key=idempotency_key
            ).exclude(case=self.get_case()).exists()
            if conflict:
                raise ApiError(
                    CONFLICT,
                    'This idempotency key belongs to another request.',
                    409,
                )
            existing = Draft.objects.filter(
                idempotency_key=idempotency_key, case=self.get_case()
            ).first()
            if existing is not None:
                return Response(
                    self.get_serializer(existing).data,
                    status=status.HTTP_200_OK,
                )
        else:
            idempotency_key = uuid.uuid4().hex

        draft = generation.generate_draft(
            self.get_case(),
            draft_type=data['draft_type'],
            user=request.user,
            idempotency_key=idempotency_key,
            question=data.get('question') or None,
            release=data.get('release'),
        )
        return Response(
            self.get_serializer(draft).data,
            status=status.HTTP_201_CREATED,
        )


class DraftScopedMixin(CaseScopedMixin):
    def get_draft(self):
        if not hasattr(self, '_draft'):
            self._draft = get_object_or_404(
                Draft.objects.select_related('case', 'created_by'),
                pk=self.kwargs['draft_id'],
                case=self.get_case(),
            )
        return self._draft


class DraftDetailView(DraftScopedMixin, generics.RetrieveUpdateAPIView):
    serializer_class = DraftSerializer

    def get_object(self):
        return self.get_draft()

    def update(self, request, *args, **kwargs):
        draft = self.get_draft()
        serializer = DraftEditSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        draft.content = serializer.validated_data['content']
        draft.is_edited = True
        if draft.status in (Draft.STATUS_FAILED, Draft.STATUS_GENERATING):
            draft.status = Draft.STATUS_PARTIAL
        draft.save(
            update_fields=['content', 'is_edited', 'status', 'updated_at']
        )
        return Response(self.get_serializer(draft).data)


class DraftExportView(DraftScopedMixin, APIView):
    """Plain-text export. Customer replies never include internal notes."""

    def get(self, request, org_id, case_id, draft_id):
        draft = self.get_draft()
        include_sources = request.query_params.get('sources', '1') not in (
            '0', 'false', 'no'
        )
        body = draft.content.strip()
        if include_sources:
            lines = []
            for citation in draft.citations.select_related(
                'document', 'revision', 'chunk'
            ).order_by('citation_number'):
                location = f"revision {citation.revision.revision}"
                if citation.chunk and citation.chunk.page_number:
                    location += f', page {citation.chunk.page_number}'
                if citation.chunk and citation.chunk.section_title:
                    location += f", section {citation.chunk.section_title}"
                lines.append(
                    f'[{citation.citation_number}] '
                    f'{citation.document.title} ({location})'
                )
            if lines:
                body += '\n\nSources:\n' + '\n'.join(lines)
        response = HttpResponse(
            body + '\n', content_type='text/plain; charset=utf-8'
        )
        response['Content-Disposition'] = (
            f'attachment; filename="{draft.draft_type}-v{draft.version}.txt"'
        )
        return response


class DraftFeedbackCreateView(DraftScopedMixin, generics.CreateAPIView):
    serializer_class = AgentFeedbackSerializer

    def perform_create(self, serializer):
        serializer.save(draft=self.get_draft(), agent=self.request.user)

    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        response.status_code = status.HTTP_201_CREATED
        return response


class SavedAnswerListCreateView(
    OrganizationScopedMixin, generics.ListCreateAPIView
):
    def get_serializer_class(self):
        if self.request.method == 'POST':
            return SavedAnswerCreateSerializer
        return SavedAnswerSerializer

    def get_queryset(self):
        queryset = SavedAnswer.objects.filter(
            organization=self.get_organization()
        ).prefetch_related('dependencies__document', 'dependencies__revision')
        review_status = self.request.query_params.get('review_status')
        if review_status:
            queryset = queryset.filter(review_status=review_status)
        return queryset.order_by('-created_at')

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        return Response(
            SavedAnswerSerializer(
                instance, context=self.get_serializer_context()
            ).data,
            status=status.HTTP_201_CREATED,
        )


class SavedAnswerDetailView(
    OrganizationScopedMixin, generics.RetrieveUpdateAPIView
):
    serializer_class = SavedAnswerSerializer

    def get_queryset(self):
        return SavedAnswer.objects.filter(
            organization=self.get_organization()
        ).prefetch_related('dependencies__document', 'dependencies__revision')

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = ReusableReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance.review_status = serializer.validated_data['review_status']
        instance.last_reviewed_by = request.user
        instance.last_reviewed_at = timezone.now()
        if serializer.validated_data.get('notes'):
            instance.notes = serializer.validated_data['notes']
        instance.save(
            update_fields=[
                'review_status', 'last_reviewed_by', 'last_reviewed_at',
                'notes', 'updated_at',
            ]
        )
        return Response(self.get_serializer(instance).data)


class MacroListCreateView(OrganizationScopedMixin, generics.ListCreateAPIView):
    def get_serializer_class(self):
        if self.request.method == 'POST':
            return MacroCreateSerializer
        return MacroSerializer

    def get_queryset(self):
        queryset = Macro.objects.filter(
            organization=self.get_organization()
        ).prefetch_related('dependencies__document', 'dependencies__revision')
        review_status = self.request.query_params.get('review_status')
        if review_status:
            queryset = queryset.filter(review_status=review_status)
        return queryset.order_by('shortcode')

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        return Response(
            MacroSerializer(
                instance, context=self.get_serializer_context()
            ).data,
            status=status.HTTP_201_CREATED,
        )


class MacroDetailView(OrganizationScopedMixin, generics.RetrieveUpdateAPIView):
    serializer_class = MacroSerializer

    def get_queryset(self):
        return Macro.objects.filter(
            organization=self.get_organization()
        ).prefetch_related('dependencies__document', 'dependencies__revision')

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = ReusableReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance.review_status = serializer.validated_data['review_status']
        instance.last_reviewed_by = request.user
        instance.last_reviewed_at = timezone.now()
        instance.save(
            update_fields=[
                'review_status', 'last_reviewed_by', 'last_reviewed_at',
                'updated_at',
            ]
        )
        return Response(self.get_serializer(instance).data)


class ChangeImpactReviewListView(OrganizationScopedMixin, generics.ListAPIView):
    serializer_class = ChangeImpactReviewSerializer

    def get_queryset(self):
        return ChangeImpactReview.objects.filter(
            organization=self.get_organization()
        ).order_by('-created_at')


class KnowledgeGapListView(OrganizationScopedMixin, generics.ListCreateAPIView):
    serializer_class = KnowledgeGapSerializer

    def get_queryset(self):
        return KnowledgeGap.objects.filter(
            organization=self.get_organization()
        ).order_by('-created_at')

    def perform_create(self, serializer):
        serializer.save(
            organization=self.get_organization(), created_by=self.request.user
        )
