"""Serializers for the product catalog and knowledge metadata API."""

from __future__ import annotations

import hashlib
import uuid

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import serializers

from billing_app import services as billing_services

from . import services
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


class OrganizationContextMixin:
    """Require the tenant resolved by the view."""

    @property
    def organization(self):
        organization = self.context.get('organization')
        if organization is None:
            raise AssertionError('organization serializer context is required')
        return organization


def _validate_org_slug(model, organization, slug, instance=None):
    queryset = model.objects.filter(organization=organization, slug=slug)
    if instance is not None and instance.pk:
        queryset = queryset.exclude(pk=instance.pk)
    if queryset.exists():
        raise serializers.ValidationError(
            {'slug': 'An item with this slug already exists.'}
        )


class ProductSerializer(OrganizationContextMixin, serializers.ModelSerializer):
    slug = serializers.SlugField(
        required=False, allow_blank=False, max_length=60
    )

    class Meta:
        model = Product
        fields = [
            'id',
            'name',
            'slug',
            'description',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, attrs):
        attrs = super().validate(attrs)
        slug = attrs.get('slug')
        if self.instance is None:
            slug = slug or slugify(attrs.get('name', ''))[:60].strip('-')
            if not slug:
                raise serializers.ValidationError(
                    {'slug': 'A slug could not be derived from the name.'}
                )
            attrs['slug'] = slug
        if slug:
            _validate_org_slug(
                Product, self.organization, slug, self.instance
            )
        return attrs


class ReleaseSerializer(OrganizationContextMixin, serializers.ModelSerializer):
    product = serializers.PrimaryKeyRelatedField(read_only=True)
    release_order = serializers.IntegerField(min_value=1, required=False)

    class Meta:
        model = Release
        fields = [
            'id',
            'product',
            'version',
            'release_order',
            'release_date',
            'end_of_support_date',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'product', 'created_at', 'updated_at']

    def validate(self, attrs):
        attrs = super().validate(attrs)
        product = self.context.get('product')
        if product is None:
            product = getattr(self.instance, 'product', None)
        if product is None:
            raise serializers.ValidationError(
                {'product': 'A product is required.'}
            )

        version = attrs.get('version', getattr(self.instance, 'version', None))
        order = attrs.get(
            'release_order', getattr(self.instance, 'release_order', None)
        )
        if self.instance is None and order is None:
            raise serializers.ValidationError(
                {'release_order': 'This field is required.'}
            )

        siblings = Release.objects.filter(product=product)
        if self.instance is not None and self.instance.pk:
            siblings = siblings.exclude(pk=self.instance.pk)
        if version and siblings.filter(version=version).exists():
            raise serializers.ValidationError(
                {'version': 'This version already exists for the product.'}
            )
        if order is not None and siblings.filter(release_order=order).exists():
            raise serializers.ValidationError(
                {
                    'release_order': (
                        'Another release already uses this order.'
                    )
                }
            )

        start = attrs.get(
            'release_date', getattr(self.instance, 'release_date', None)
        )
        end = attrs.get(
            'end_of_support_date',
            getattr(self.instance, 'end_of_support_date', None),
        )
        if start and end and end < start:
            raise serializers.ValidationError(
                {
                    'end_of_support_date': (
                        'End of support cannot precede the release date.'
                    )
                }
            )
        return attrs


class SubscriptionPlanSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    slug = serializers.SlugField(
        required=False, allow_blank=False, max_length=60
    )

    class Meta:
        model = SubscriptionPlan
        fields = [
            'id',
            'name',
            'slug',
            'description',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, attrs):
        attrs = super().validate(attrs)
        slug = attrs.get('slug')
        if self.instance is None:
            slug = slug or slugify(attrs.get('name', ''))[:60].strip('-')
            if not slug:
                raise serializers.ValidationError(
                    {'slug': 'A slug could not be derived from the name.'}
                )
            attrs['slug'] = slug
        if slug:
            _validate_org_slug(
                SubscriptionPlan, self.organization, slug, self.instance
            )
        return attrs


class DeploymentTypeSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    slug = serializers.SlugField(
        required=False, allow_blank=False, max_length=60
    )

    class Meta:
        model = DeploymentType
        fields = [
            'id',
            'name',
            'slug',
            'description',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, attrs):
        attrs = super().validate(attrs)
        slug = attrs.get('slug')
        if self.instance is None:
            slug = slug or slugify(attrs.get('name', ''))[:60].strip('-')
            if not slug:
                raise serializers.ValidationError(
                    {'slug': 'A slug could not be derived from the name.'}
                )
            attrs['slug'] = slug
        if slug:
            _validate_org_slug(
                DeploymentType, self.organization, slug, self.instance
            )
        return attrs


class CustomerAccountSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    external_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=100
    )

    class Meta:
        model = CustomerAccount
        fields = [
            'id',
            'name',
            'external_id',
            'notes',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_external_id(self, value):
        value = (value or '').strip() or None
        if value:
            queryset = CustomerAccount.objects.filter(
                organization=self.organization, external_id=value
            )
            if self.instance is not None and self.instance.pk:
                queryset = queryset.exclude(pk=self.instance.pk)
            if queryset.exists():
                raise serializers.ValidationError(
                    'Another customer already uses this external id.'
                )
        return value


class CustomerEnvironmentSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    customer_account = serializers.PrimaryKeyRelatedField(read_only=True)
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.all()
    )
    release = serializers.PrimaryKeyRelatedField(queryset=Release.objects.all())
    subscription_plan = serializers.PrimaryKeyRelatedField(
        queryset=SubscriptionPlan.objects.all(),
        required=False,
        allow_null=True,
    )
    deployment_type = serializers.PrimaryKeyRelatedField(
        queryset=DeploymentType.objects.all(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = CustomerEnvironment
        fields = [
            'id',
            'customer_account',
            'product',
            'release',
            'subscription_plan',
            'deployment_type',
            'name',
            'is_primary',
            'notes',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'customer_account', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        organization = self.context.get('organization')
        if organization is not None:
            self.fields['product'].queryset = Product.objects.filter(
                organization=organization
            )
            self.fields['release'].queryset = Release.objects.filter(
                product__organization=organization
            )
            self.fields[
                'subscription_plan'
            ].queryset = SubscriptionPlan.objects.filter(
                organization=organization
            )
            self.fields[
                'deployment_type'
            ].queryset = DeploymentType.objects.filter(
                organization=organization
            )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        customer = self.context.get('customer_account')
        if customer is None:
            customer = getattr(self.instance, 'customer_account', None)
        if customer is None:
            raise serializers.ValidationError(
                {'customer_account': 'A customer account is required.'}
            )

        product = attrs.get('product', getattr(self.instance, 'product', None))
        release = attrs.get('release', getattr(self.instance, 'release', None))
        if product is None or release is None:
            raise serializers.ValidationError(
                {'release': 'A product and release are required.'}
            )
        if release.product_id != product.id:
            raise serializers.ValidationError(
                {'release': 'The release does not belong to this product.'}
            )

        for field in ('subscription_plan', 'deployment_type'):
            value = attrs.get(field, getattr(self.instance, field, None))
            if value is not None and value.organization_id != self.organization.id:
                raise serializers.ValidationError(
                    {field: 'This item belongs to another organization.'}
                )

        name = attrs.get('name', getattr(self.instance, 'name', None))
        siblings = CustomerEnvironment.objects.filter(
            customer_account=customer, name=name
        )
        if self.instance is not None and self.instance.pk:
            siblings = siblings.exclude(pk=self.instance.pk)
        if name and siblings.exists():
            raise serializers.ValidationError(
                {'name': 'This customer already has an environment with this name.'}
            )
        return attrs


class KnowledgeDocumentSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    content = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=False,
        trim_whitespace=False,
    )
    is_eligible = serializers.SerializerMethodField()

    class Meta:
        model = KnowledgeDocument
        fields = [
            'id',
            'title',
            'file_type',
            'file_size_bytes',
            'content_hash',
            'classification',
            'approval_status',
            'approved_by',
            'approved_at',
            'expires_at',
            'revision',
            'active_revision',
            'processing_status',
            'processing_error',
            'processed_at',
            'owner',
            'requires_reupload',
            'legacy_source_id',
            'legacy_metadata',
            'content',
            'is_eligible',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'file_size_bytes',
            'content_hash',
            'approval_status',
            'approved_by',
            'approved_at',
            'revision',
            'active_revision',
            'processing_status',
            'processing_error',
            'processed_at',
            'owner',
            'requires_reupload',
            'legacy_source_id',
            'legacy_metadata',
            'created_at',
            'updated_at',
        ]

    def get_is_eligible(self, obj):
        now = timezone.now()
        return bool(
            obj.approval_status == KnowledgeDocument.APPROVAL_APPROVED
            and obj.active_revision is not None
            and (obj.expires_at is None or obj.expires_at > now)
            and obj.organization.is_active
        )

    def validate_file_type(self, value):
        if self.instance is not None and value != self.instance.file_type:
            raise serializers.ValidationError(
                'The file type cannot be changed after creation.'
            )
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        instance = self.instance
        if (
            instance is not None
            and instance.approval_status == KnowledgeDocument.APPROVAL_ARCHIVED
        ):
            raise serializers.ValidationError(
                'Archived documents cannot be edited.'
            )

        file_type = attrs.get(
            'file_type', getattr(instance, 'file_type', None)
        )
        content = attrs.get('content')
        binary_types = (
            KnowledgeDocument.FILE_TYPE_PDF,
            KnowledgeDocument.FILE_TYPE_DOCX,
        )
        if content is not None and file_type in binary_types:
            raise serializers.ValidationError(
                {
                    'content': (
                        'Binary documents must be uploaded as a file; text '
                        'content is only accepted for text types.'
                    )
                }
            )
        if (
            instance is None
            and file_type == KnowledgeDocument.FILE_TYPE_ARTICLE
            and not content
        ):
            raise serializers.ValidationError(
                {'content': 'Manual articles require content.'}
            )
        return attrs

    def create(self, validated_data):
        content = validated_data.pop('content', None)
        request = self.context['request']
        document = KnowledgeDocument(
            id=uuid.uuid4(),
            organization=self.organization,
            owner=request.user,
            **validated_data,
        )
        if content is not None:
            encoded = content.encode('utf-8')
            document.content_hash = hashlib.sha256(encoded).hexdigest()
            document.file_size_bytes = len(encoded)
            document.requires_reupload = False
        else:
            document.content_hash = ''
            document.requires_reupload = (
                document.file_type != KnowledgeDocument.FILE_TYPE_ARTICLE
            )
        reservations = billing_services.reserve_document_reservations(
            self.organization,
            document.id,
            is_new_document=True,
            storage_bytes=0,
        )
        try:
            with transaction.atomic():
                document.save()
            if content is not None:
                services.create_document_revision(document, content)
            billing_services.settle_quotas(reservations)
        except Exception:
            billing_services.release_quotas(reservations)
            KnowledgeDocument.objects.filter(pk=document.pk).delete()
            raise
        if content is not None:
            document.refresh_from_db()
        return document

    def update(self, instance, validated_data):
        content = validated_data.pop('content', None)
        previous_classification = instance.classification
        with transaction.atomic():
            for field, value in validated_data.items():
                setattr(instance, field, value)
            instance.save()
            if (
                previous_classification
                == KnowledgeDocument.CLASSIFICATION_CUSTOMER
                and instance.classification
                == KnowledgeDocument.CLASSIFICATION_INTERNAL
            ):
                instance.customer_restrictions.all().delete()
        # Embedding happens outside the transaction and may make a provider
        # call; failure is recorded on the revision rather than rolling back
        # the edit.
        if content is not None:
            services.create_document_revision(instance, content)
        instance.refresh_from_db()
        return instance


class DocumentRevisionSerializer(serializers.ModelSerializer):
    """Read-only immutable revision, including extracted text for review."""

    class Meta:
        model = DocumentRevision
        fields = [
            'id',
            'revision',
            'file',
            'file_size_bytes',
            'content_hash',
            'extracted_text',
            'word_count',
            'embedding_model',
            'embedding_dimensions',
            'status',
            'error_message',
            'extractor',
            'page_count',
            'processed_at',
            'created_at',
        ]
        read_only_fields = fields


class KnowledgeDocumentReleaseSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    document = serializers.PrimaryKeyRelatedField(read_only=True)
    release = serializers.PrimaryKeyRelatedField(
        queryset=Release.objects.all(), required=False, allow_null=True
    )
    applies_from_release = serializers.PrimaryKeyRelatedField(
        queryset=Release.objects.all(), required=False, allow_null=True
    )
    applies_to_release = serializers.PrimaryKeyRelatedField(
        queryset=Release.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = KnowledgeDocumentRelease
        fields = [
            'id',
            'document',
            'release',
            'applies_from_release',
            'applies_to_release',
            'is_universal',
            'created_at',
        ]
        read_only_fields = ['id', 'document', 'created_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        organization = self.context.get('organization')
        if organization is not None:
            releases = Release.objects.filter(
                product__organization=organization
            )
            for field in (
                'release',
                'applies_from_release',
                'applies_to_release',
            ):
                self.fields[field].queryset = releases

    def validate(self, attrs):
        attrs = super().validate(attrs)
        document = self.context.get('document')
        if document is None:
            document = getattr(self.instance, 'document', None)
        if document is None:
            raise serializers.ValidationError(
                {'document': 'A document is required.'}
            )

        universal = attrs.get(
            'is_universal', getattr(self.instance, 'is_universal', False)
        )
        release = attrs.get(
            'release', getattr(self.instance, 'release', None)
        )
        start = attrs.get(
            'applies_from_release',
            getattr(self.instance, 'applies_from_release', None),
        )
        end = attrs.get(
            'applies_to_release',
            getattr(self.instance, 'applies_to_release', None),
        )

        siblings = KnowledgeDocumentRelease.objects.filter(document=document)
        if self.instance is not None and self.instance.pk:
            siblings = siblings.exclude(pk=self.instance.pk)

        if universal:
            if release or start or end:
                raise serializers.ValidationError(
                    {
                        'is_universal': (
                            'A universal rule cannot also name a release or '
                            'interval.'
                        )
                    }
                )
            if siblings.exists():
                raise serializers.ValidationError(
                    {
                        'is_universal': (
                            'Remove the other release rules before making the '
                            'document universal.'
                        )
                    }
                )
        elif release:
            if start or end:
                raise serializers.ValidationError(
                    {
                        'release': (
                            'A release-specific rule cannot also define an '
                            'interval.'
                        )
                    }
                )
            if siblings.filter(release=release).exists():
                raise serializers.ValidationError(
                    {'release': 'This release is already covered.'}
                )
        else:
            if start is None:
                raise serializers.ValidationError(
                    {
                        'applies_from_release': (
                            'Provide a release, an interval, or mark the rule '
                            'universal.'
                        )
                    }
                )
            if end is not None:
                if end.product_id != start.product_id:
                    raise serializers.ValidationError(
                        {
                            'applies_to_release': (
                                'Interval endpoints must belong to the same '
                                'product.'
                            )
                        }
                    )
                if end.release_order < start.release_order:
                    raise serializers.ValidationError(
                        {
                            'applies_to_release': (
                                'The interval ends before it starts.'
                            )
                        }
                    )
        return attrs


class KnowledgeCustomerRestrictionSerializer(
    OrganizationContextMixin, serializers.ModelSerializer
):
    document = serializers.PrimaryKeyRelatedField(read_only=True)
    customer_account = serializers.PrimaryKeyRelatedField(
        queryset=CustomerAccount.objects.all()
    )

    class Meta:
        model = KnowledgeCustomerRestriction
        fields = ['id', 'document', 'customer_account', 'created_at']
        read_only_fields = ['id', 'document', 'created_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        organization = self.context.get('organization')
        if organization is not None:
            self.fields[
                'customer_account'
            ].queryset = CustomerAccount.objects.filter(
                organization=organization
            )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        document = self.context.get('document')
        if document is None:
            document = getattr(self.instance, 'document', None)
        if document is None:
            raise serializers.ValidationError(
                {'document': 'A document is required.'}
            )
        if (
            document.classification
            != KnowledgeDocument.CLASSIFICATION_CUSTOMER
        ):
            raise serializers.ValidationError(
                {
                    'document': (
                        'Only customer-visible documents can be restricted to '
                        'named customers.'
                    )
                }
            )
        customer = attrs.get('customer_account')
        if customer is not None and KnowledgeCustomerRestriction.objects.filter(
            document=document, customer_account=customer
        ).exists():
            raise serializers.ValidationError(
                {'customer_account': 'This customer is already restricted.'}
            )
        return attrs


class KnowledgeSearchQuerySerializer(serializers.Serializer):
    """Validated parameters for the shared hybrid search service."""

    q = serializers.CharField(
        min_length=2, max_length=500, trim_whitespace=True
    )
    release = serializers.UUIDField(required=False, allow_null=True)
    customer = serializers.UUIDField(required=False, allow_null=True)
    audience = serializers.ChoiceField(
        choices=['team', 'customer'], default='team'
    )
    limit = serializers.IntegerField(
        min_value=1, max_value=50, required=False
    )
    diagnostics = serializers.BooleanField(default=False)

    def validate_release(self, value):
        if value is None:
            return None
        release = Release.objects.filter(
            pk=value, product__organization=self.context.get('organization')
        ).first()
        if release is None:
            raise serializers.ValidationError('Unknown release.')
        return release

    def validate_customer(self, value):
        if value is None:
            return None
        customer = CustomerAccount.objects.filter(
            pk=value, organization=self.context.get('organization')
        ).first()
        if customer is None:
            raise serializers.ValidationError('Unknown customer.')
        return customer
