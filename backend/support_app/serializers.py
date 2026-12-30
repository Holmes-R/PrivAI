"""Serializers for support cases, drafts, feedback and reusable answers."""

from __future__ import annotations

import uuid

from django.db import transaction
from rest_framework import serializers

from core_app.models import Membership, User
from knowledge_app.models import (
    CustomerAccount,
    CustomerEnvironment,
    KnowledgeDocument,
    Product,
    Release,
)

from .generation import citation_warnings
from .models import (
    AgentFeedback,
    CaseMessage,
    ChangeImpactReview,
    Draft,
    DraftCitation,
    DraftClaim,
    KnowledgeGap,
    Macro,
    MacroDependency,
    SavedAnswer,
    SavedAnswerDependency,
    SupportCase,
)


class OrganizationContextMixin:
    @property
    def organization(self):
        organization = self.context.get('organization')
        if organization is None:
            raise AssertionError('organization serializer context is required')
        return organization


class SupportCaseSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    customer_account = serializers.PrimaryKeyRelatedField(
        queryset=CustomerAccount.objects.none()
    )
    customer_environment = serializers.PrimaryKeyRelatedField(
        queryset=CustomerEnvironment.objects.none(),
        required=False,
        allow_null=True,
    )
    agent = serializers.PrimaryKeyRelatedField(read_only=True)
    message_count = serializers.SerializerMethodField()

    class Meta:
        model = SupportCase
        fields = [
            'id',
            'customer_account',
            'customer_environment',
            'agent',
            'title',
            'external_ticket_id',
            'status',
            'message_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'agent', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        organization = self.context.get('organization')
        if organization is not None:
            self.fields['customer_account'].queryset = (
                CustomerAccount.objects.filter(
                    organization=organization, is_active=True
                )
            )
            self.fields['customer_environment'].queryset = (
                CustomerEnvironment.objects.filter(
                    customer_account__organization=organization
                )
            )

    def get_message_count(self, obj):
        return obj.messages.count()

    def validate(self, attrs):
        attrs = super().validate(attrs)
        customer = attrs.get(
            'customer_account', getattr(self.instance, 'customer_account', None)
        )
        environment = attrs.get(
            'customer_environment',
            getattr(self.instance, 'customer_environment', None),
        )
        if (
            environment is not None
            and customer is not None
            and environment.customer_account_id != customer.id
        ):
            raise serializers.ValidationError(
                {
                    'customer_environment': (
                        'This environment belongs to another customer.'
                    )
                }
            )
        return attrs


class CaseMessageSerializer(serializers.ModelSerializer):
    author = serializers.PrimaryKeyRelatedField(read_only=True)
    is_internal = serializers.SerializerMethodField()

    class Meta:
        model = CaseMessage
        fields = [
            'id',
            'content',
            'author',
            'is_customer_visible',
            'is_internal',
            'created_at',
        ]
        read_only_fields = ['id', 'author', 'created_at']

    def get_is_internal(self, obj):
        return not obj.is_customer_visible

    def validate_content(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('A message cannot be empty.')
        if len(value) > 20000:
            raise serializers.ValidationError('The message is too long.')
        return value


class DraftCitationSerializer(serializers.ModelSerializer):
    document_title = serializers.CharField(
        source='document.title', read_only=True
    )
    document_id = serializers.UUIDField(source='document.id', read_only=True)
    revision_number = serializers.IntegerField(
        source='revision.revision', read_only=True
    )
    page_number = serializers.IntegerField(
        source='chunk.page_number', read_only=True
    )
    section_title = serializers.CharField(
        source='chunk.section_title', read_only=True
    )

    class Meta:
        model = DraftCitation
        fields = [
            'citation_number',
            'document_id',
            'document_title',
            'revision_number',
            'page_number',
            'section_title',
            'relevance_score',
        ]


class DraftClaimSerializer(serializers.ModelSerializer):
    class Meta:
        model = DraftClaim
        fields = [
            'id',
            'claim_text',
            'citation_numbers',
            'supported',
            'support_score',
            'invalid_citation_numbers',
            'start_offset',
            'end_offset',
        ]


class DraftSerializer(serializers.ModelSerializer):
    citations = DraftCitationSerializer(many=True, read_only=True)
    claims = DraftClaimSerializer(many=True, read_only=True)
    warnings = serializers.SerializerMethodField()
    created_by = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = Draft
        fields = [
            'id',
            'case',
            'version',
            'draft_type',
            'content',
            'is_edited',
            'status',
            'provider_outcome',
            'error_code',
            'clarifying_questions',
            'escalation_needed',
            'escalation_reason',
            'generation_model',
            'generation_tokens_input',
            'generation_tokens_output',
            'generation_config',
            'retrieval_latency_ms',
            'generation_latency_ms',
            'citations',
            'claims',
            'warnings',
            'created_by',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_warnings(self, obj):
        return citation_warnings(obj)


class DraftGenerateSerializer(serializers.Serializer):
    draft_type = serializers.ChoiceField(choices=Draft.TYPE_CHOICES)
    release = serializers.UUIDField(required=False, allow_null=True)
    question = serializers.CharField(
        required=False, allow_blank=True, max_length=2000
    )
    idempotency_key = serializers.CharField(
        required=False, allow_blank=False, max_length=64
    )

    def validate_release(self, value):
        if value is None:
            return None
        release = Release.objects.filter(
            pk=value, product__organization=self.context.get('organization')
        ).first()
        if release is None:
            raise serializers.ValidationError('Unknown release.')
        return release

    def validate(self, attrs):
        attrs = super().validate(attrs)
        release = attrs.get('release')
        case = self.context.get('case')
        if (
            release is not None
            and case is not None
            and case.customer_environment_id
            and release.product_id
            != case.customer_environment.product_id
        ):
            raise serializers.ValidationError(
                {
                    'release': (
                        'The release does not belong to the case product.'
                    )
                }
            )
        return attrs

    def validate_question(self, value):
        if value is None:
            return ''
        return value.strip()


class DraftEditSerializer(serializers.Serializer):
    content = serializers.CharField(max_length=50000)

    def validate_content(self, value):
        if not value.strip():
            raise serializers.ValidationError('The draft cannot be empty.')
        return value


class AgentFeedbackSerializer(serializers.ModelSerializer):
    knowledge_gap = serializers.PrimaryKeyRelatedField(
        queryset=KnowledgeGap.objects.none(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = AgentFeedback
        fields = ['id', 'feedback_type', 'comment', 'knowledge_gap', 'created_at']
        read_only_fields = ['id', 'created_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        organization = self.context.get('organization')
        if organization is not None:
            self.fields['knowledge_gap'].queryset = KnowledgeGap.objects.filter(
                organization=organization
            )

    def validate_comment(self, value):
        value = value.strip()
        if len(value) < 3:
            raise serializers.ValidationError('Describe the issue briefly.')
        return value[:5000]


class DependencySerializer(serializers.Serializer):
    document_id = serializers.UUIDField(source='document.id')
    document_title = serializers.CharField(source='document.title')
    revision_number = serializers.IntegerField(source='revision.revision')
    chunk_id = serializers.SerializerMethodField()
    page_number = serializers.SerializerMethodField()

    def get_chunk_id(self, obj):
        return obj.chunk.chunk_id if obj.chunk_id else None

    def get_page_number(self, obj):
        return obj.chunk.page_number if obj.chunk_id else None


class SavedAnswerSerializer(OrganizationContextMixin, serializers.ModelSerializer):
    dependencies = DependencySerializer(many=True, read_only=True)

    class Meta:
        model = SavedAnswer
        fields = [
            'id',
            'title',
            'question_pattern',
            'answer_template',
            'notes',
            'review_status',
            'last_reviewed_by',
            'last_reviewed_at',
            'dependencies',
            'created_by',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id', 'review_status', 'last_reviewed_by', 'last_reviewed_at',
            'dependencies', 'created_by', 'created_at', 'updated_at',
        ]


class SavedAnswerCreateSerializer(OrganizationContextMixin, serializers.Serializer):
    draft = serializers.UUIDField()
    title = serializers.CharField(max_length=255)
    question_pattern = serializers.CharField(required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)

    def validate_draft(self, value):
        draft = (
            Draft.objects.filter(
                pk=value,
                case__organization=self.organization,
                status__in=[
                    Draft.STATUS_COMPLETE,
                    Draft.STATUS_PARTIAL,
                ],
            )
            .select_related('case')
            .first()
        )
        if draft is None:
            raise serializers.ValidationError('Draft not found.')
        return draft

    def create(self, validated_data):
        draft = validated_data['draft']
        warnings = citation_warnings(draft)
        with transaction.atomic():
            answer = SavedAnswer.objects.create(
                organization=self.organization,
                title=validated_data['title'].strip(),
                question_pattern=validated_data.get(
                    'question_pattern', ''
                ).strip(),
                answer_template=draft.content,
                notes=validated_data.get('notes', '').strip(),
                created_by=self.context['request'].user,
                review_status=(
                    SavedAnswer.REVIEW_NEEDS_REVIEW
                    if warnings
                    else SavedAnswer.REVIEW_CURRENT
                ),
            )
            dependencies = []
            for citation in draft.citations.select_related(
                'document', 'revision', 'chunk'
            ):
                dependencies.append(
                    SavedAnswerDependency(
                        saved_answer=answer,
                        document=citation.document,
                        revision=citation.revision,
                        chunk=citation.chunk,
                    )
                )
            if dependencies:
                SavedAnswerDependency.objects.bulk_create(dependencies)
        return answer


class MacroSerializer(OrganizationContextMixin, serializers.ModelSerializer):
    dependencies = DependencySerializer(many=True, read_only=True)

    class Meta:
        model = Macro
        fields = [
            'id',
            'shortcode',
            'title',
            'content',
            'review_status',
            'last_reviewed_by',
            'last_reviewed_at',
            'dependencies',
            'created_by',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id', 'review_status', 'last_reviewed_by', 'last_reviewed_at',
            'dependencies', 'created_by', 'created_at', 'updated_at',
        ]


class MacroCreateSerializer(OrganizationContextMixin, serializers.Serializer):
    draft = serializers.UUIDField()
    shortcode = serializers.RegexField(
        r'^[a-z0-9][a-z0-9_-]{1,59}$',
        error_messages={
            'invalid': 'Use lowercase letters, numbers, - or _ (2-60 chars).'
        },
    )
    title = serializers.CharField(max_length=255)
    notes = serializers.CharField(required=False, allow_blank=True)

    def validate_draft(self, value):
        draft = (
            Draft.objects.filter(
                pk=value,
                case__organization=self.organization,
                status__in=[
                    Draft.STATUS_COMPLETE,
                    Draft.STATUS_PARTIAL,
                ],
            )
            .select_related('case')
            .first()
        )
        if draft is None:
            raise serializers.ValidationError('Draft not found.')
        return draft

    def validate_shortcode(self, value):
        if Macro.objects.filter(
            organization=self.organization, shortcode=value
        ).exists():
            raise serializers.ValidationError(
                'This shortcode already exists.'
            )
        return value

    def create(self, validated_data):
        draft = validated_data['draft']
        warnings = citation_warnings(draft)
        with transaction.atomic():
            macro = Macro.objects.create(
                organization=self.organization,
                shortcode=validated_data['shortcode'],
                title=validated_data['title'].strip(),
                content=draft.content,
                created_by=self.context['request'].user,
                review_status=(
                    Macro.REVIEW_NEEDS_REVIEW if warnings else Macro.REVIEW_CURRENT
                ),
            )
            dependencies = [
                MacroDependency(
                    macro=macro,
                    document=citation.document,
                    revision=citation.revision,
                    chunk=citation.chunk,
                )
                for citation in draft.citations.select_related(
                    'document', 'revision', 'chunk'
                )
            ]
            if dependencies:
                MacroDependency.objects.bulk_create(dependencies)
        return macro


class ReusableReviewSerializer(serializers.Serializer):
    review_status = serializers.ChoiceField(
        choices=['current', 'needs_review', 'outdated']
    )
    notes = serializers.CharField(required=False, allow_blank=True)


class ChangeImpactReviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChangeImpactReview
        fields = [
            'id',
            'organization',
            'document',
            'old_revision',
            'new_revision',
            'status',
            'assigned_to',
            'reviewed_by',
            'decision',
            'notes',
            'created_at',
            'completed_at',
        ]
        read_only_fields = fields


class KnowledgeGapSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    organization = serializers.PrimaryKeyRelatedField(read_only=True)
    created_by = serializers.PrimaryKeyRelatedField(read_only=True)
    affected_product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.none(),
        required=False,
        allow_null=True,
    )
    affected_releases = serializers.JSONField(required=False)
    assigned_to = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.none(),
        required=False,
        allow_null=True,
    )
    resolved_by_document = serializers.PrimaryKeyRelatedField(
        queryset=KnowledgeDocument.objects.none(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = KnowledgeGap
        fields = [
            'id',
            'organization',
            'title',
            'description',
            'question_patterns',
            'affected_product',
            'affected_releases',
            'status',
            'assigned_to',
            'resolved_by_document',
            'created_by',
            'created_at',
            'resolved_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'status',
            'created_by',
            'created_at',
            'resolved_at',
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        organization = self.context.get('organization')
        if organization is not None:
            self.fields['affected_product'].queryset = Product.objects.filter(
                organization=organization
            )
            self.fields['assigned_to'].queryset = User.objects.filter(
                memberships__organization=organization
            ).distinct()
            self.fields[
                'resolved_by_document'
            ].queryset = KnowledgeDocument.objects.filter(
                organization=organization
            )

    def validate_affected_releases(self, value):
        if value is None:
            raise serializers.ValidationError(
                'Provide a list of release ids.'
            )
        if not isinstance(value, list):
            raise serializers.ValidationError(
                'Enter a list of release ids.'
            )
        release_ids = []
        seen = set()
        for item in value:
            if isinstance(item, (dict, list)):
                raise serializers.ValidationError(
                    'Each release id must be a valid UUID.'
                )
            try:
                normalized = str(uuid.UUID(str(item)))
            except (AttributeError, TypeError, ValueError):
                raise serializers.ValidationError(
                    'Each release id must be a valid UUID.'
                )
            if normalized not in seen:
                seen.add(normalized)
                release_ids.append(normalized)
        return release_ids

    def validate(self, attrs):
        attrs = super().validate(attrs)
        organization = self.organization
        instance = self.instance

        affected_product = attrs.get(
            'affected_product',
            getattr(instance, 'affected_product', None),
        )
        if (
            affected_product is not None
            and affected_product.organization_id != organization.id
        ):
            raise serializers.ValidationError(
                {
                    'affected_product': (
                        'This product belongs to another organization.'
                    )
                }
            )

        release_ids = attrs.get(
            'affected_releases',
            getattr(instance, 'affected_releases', None) or [],
        )
        if release_ids:
            releases = {
                str(release.id): release
                for release in Release.objects.filter(
                    pk__in=release_ids,
                    product__organization=organization,
                ).select_related('product')
            }
            if len(releases) != len(release_ids):
                raise serializers.ValidationError(
                    {
                        'affected_releases': (
                            'One or more releases do not belong to this '
                            'organization.'
                        )
                    }
                )
            ordered_releases = [releases[release_id] for release_id in release_ids]
            if affected_product is not None:
                if any(
                    release.product_id != affected_product.id
                    for release in ordered_releases
                ):
                    raise serializers.ValidationError(
                        {
                            'affected_releases': (
                                'Affected releases must belong to the '
                                'affected product.'
                            )
                        }
                    )
            else:
                product_ids = {
                    release.product_id for release in ordered_releases
                }
                if len(product_ids) > 1:
                    raise serializers.ValidationError(
                        {
                            'affected_releases': (
                                'Affected releases must belong to the same '
                                'product.'
                            )
                        }
                    )

        assigned_to = attrs.get(
            'assigned_to', getattr(instance, 'assigned_to', None)
        )
        if assigned_to is not None and not Membership.objects.filter(
            organization=organization, user=assigned_to
        ).exists():
            raise serializers.ValidationError(
                {
                    'assigned_to': (
                        'This user is not a member of this organization.'
                    )
                }
            )

        document = attrs.get(
            'resolved_by_document',
            getattr(instance, 'resolved_by_document', None),
        )
        if (
            document is not None
            and document.organization_id != organization.id
        ):
            raise serializers.ValidationError(
                {
                    'resolved_by_document': (
                        'This document belongs to another organization.'
                    )
                }
            )
        return attrs

