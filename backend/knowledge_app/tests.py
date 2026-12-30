"""Tests for the product catalog, knowledge metadata and eligibility rules."""

import hashlib
from datetime import timedelta

from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from billing_app.models import PlanLimits, Subscription
from core_app.models import Membership, Organization, User

from .eligibility import (
    document_allowed_for_customer,
    document_applies_to_release,
    eligible_documents,
)
from .models import (
    CustomerAccount,
    CustomerEnvironment,
    DocumentRevision,
    KnowledgeCustomerRestriction,
    KnowledgeDocument,
    KnowledgeDocumentRelease,
    Product,
    Release,
    SubscriptionPlan,
)


def make_user(email, verified=True):
    user = User.objects.create_user(
        email=email,
        password='CorrectHorse9Battery',
        first_name='Test',
        last_name='User',
    )
    if verified:
        user.email_verified_at = timezone.now()
        user.is_active = True
        user.save(update_fields=['email_verified_at', 'is_active'])
    return user


class KnowledgeApiTestCase(APITestCase):
    """Shared fixtures: one tenant with owner, manager and agent."""

    def setUp(self):
        self.owner = make_user('owner@example.com')
        self.manager = make_user('manager@example.com')
        self.agent = make_user('agent@example.com')
        self.outsider = make_user('outsider@example.com')
        self.organization = Organization.objects.create_organization(
            'Acme Support', self.owner
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.manager,
            role=Membership.ROLE_KNOWLEDGE_MANAGER,
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.agent,
            role=Membership.ROLE_SUPPORT_AGENT,
        )
        self.other_organization = Organization.objects.create_organization(
            'Other Tenant', self.outsider
        )
        now = timezone.now()
        self.subscription = Subscription.objects.create(
            organization=self.organization,
            stripe_subscription_id=f'sub-{self.organization.id}',
            stripe_price_id='price-test',
            status=Subscription.STATUS_ACTIVE,
            current_period_start=now,
            current_period_end=now + timedelta(days=30),
        )
        PlanLimits.objects.create(
            subscription=self.subscription,
            max_agent_seats=100,
            max_storage_bytes=100 * 1024 * 1024,
            max_documents=1000,
            monthly_generation_allowance=1000,
        )
        self.client.force_authenticate(self.owner)

    def url(self, path):
        return f'/api/v2/organizations/{self.organization.id}/{path}'

    def make_product(self, name='Widget', organization=None):
        organization = organization or self.organization
        return Product.objects.create(
            organization=organization,
            name=name,
            slug=f'{name.lower().replace(" ", "-")}-{Product.objects.count()}',
        )

    def make_release(self, product=None, version='1.0', order=10, **kwargs):
        product = product or self.make_product()
        return Release.objects.create(
            product=product, version=version, release_order=order, **kwargs
        )

    def make_document(self, **overrides):
        values = {
            'organization': self.organization,
            'owner': self.owner,
            'title': 'Widget reset guide',
            'file_type': KnowledgeDocument.FILE_TYPE_ARTICLE,
            'content_hash': 'a' * 64,
            'revision': 1,
        }
        values.update(overrides)
        return KnowledgeDocument.objects.create(**values)

    def create_article(self, title='Widget reset guide', content='Press reset.'):
        response = self.client.post(
            self.url('knowledge/'),
            {
                'title': title,
                'file_type': KnowledgeDocument.FILE_TYPE_ARTICLE,
                'content': content,
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return KnowledgeDocument.objects.get(pk=response.data['id'])

    def approve(self, document):
        self.client.force_authenticate(self.manager)
        response = self.client.post(
            self.url(f'knowledge/{document.id}/approve/'), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        document.refresh_from_db()
        return document


class CatalogPermissionTests(KnowledgeApiTestCase):
    def test_agent_cannot_create_a_product(self):
        self.client.force_authenticate(self.agent)
        response = self.client.post(
            self.url('products/'), {'name': 'Agent Product'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['error']['code'], 'permission_denied')

    def test_agent_can_read_products(self):
        self.make_product()
        self.client.force_authenticate(self.agent)
        response = self.client.get(self.url('products/'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)

    def test_non_member_gets_404_not_403(self):
        self.client.force_authenticate(self.outsider)
        response = self.client.get(self.url('products/'))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error']['code'], 'not_found')


class ProductApiTests(KnowledgeApiTestCase):
    def test_create_derives_a_slug(self):
        response = self.client.post(
            self.url('products/'),
            {'name': 'Widget Enterprise', 'description': 'Flagship'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['slug'], 'widget-enterprise')
        self.assertEqual(
            Product.objects.get(pk=response.data['id']).organization,
            self.organization,
        )

    def test_duplicate_slug_is_rejected(self):
        self.client.post(
            self.url('products/'), {'name': 'Widget'}, format='json'
        )
        response = self.client.post(
            self.url('products/'), {'name': 'Widget'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('slug', response.data['error']['fields'])

    def test_list_is_scoped_to_the_tenant(self):
        self.make_product('Mine')
        self.make_product('Theirs', organization=self.other_organization)
        response = self.client.get(self.url('products/'))
        names = [row['name'] for row in response.data['results']]
        self.assertEqual(names, ['Mine'])

    def test_cross_tenant_detail_is_404(self):
        product = self.make_product(
            'Hidden', organization=self.other_organization
        )
        response = self.client.get(self.url(f'products/{product.id}/'))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_blocked_when_a_environment_uses_the_product(self):
        product = self.make_product()
        release = self.make_release(product=product)
        customer = CustomerAccount.objects.create(
            organization=self.organization, name='Customer'
        )
        CustomerEnvironment.objects.create(
            customer_account=customer,
            product=product,
            release=release,
            name='Production',
        )
        response = self.client.delete(self.url(f'products/{product.id}/'))
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(Product.objects.filter(pk=product.id).exists())


class ReleaseApiTests(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.product = self.make_product()

    def post_release(self, **payload):
        return self.client.post(
            self.url(f'products/{self.product.id}/releases/'),
            payload,
            format='json',
        )

    def test_explicit_order_controls_ordering(self):
        self.post_release(version='1.10', release_order=2)
        self.post_release(version='1.9', release_order=1)
        response = self.client.get(
            self.url(f'products/{self.product.id}/releases/')
        )
        versions = [row['version'] for row in response.data['results']]
        self.assertEqual(versions, ['1.9', '1.10'])

    def test_release_order_is_required(self):
        response = self.post_release(version='1.0')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('release_order', response.data['error']['fields'])

    def test_duplicate_version_and_order_are_rejected(self):
        self.post_release(version='1.0', release_order=1)
        duplicate_version = self.post_release(
            version='1.0', release_order=2
        )
        duplicate_order = self.post_release(version='2.0', release_order=1)
        self.assertEqual(
            duplicate_version.status_code, status.HTTP_400_BAD_REQUEST
        )
        self.assertEqual(
            duplicate_order.status_code, status.HTTP_400_BAD_REQUEST
        )

    def test_end_of_support_cannot_precede_release_date(self):
        today = timezone.now().date()
        response = self.post_release(
            version='1.0',
            release_order=1,
            release_date=today.isoformat(),
            end_of_support_date=(today - timedelta(days=1)).isoformat(),
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'end_of_support_date', response.data['error']['fields']
        )

    def test_delete_blocked_when_a_environment_uses_the_release(self):
        release = self.make_release(product=self.product)
        customer = CustomerAccount.objects.create(
            organization=self.organization, name='Customer'
        )
        CustomerEnvironment.objects.create(
            customer_account=customer,
            product=self.product,
            release=release,
            name='Production',
        )
        response = self.client.delete(
            self.url(
                f'products/{self.product.id}/releases/{release.id}/'
            )
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)


class CatalogListsTests(KnowledgeApiTestCase):
    def test_subscription_plan_crud_and_slug(self):
        response = self.client.post(
            self.url('subscription-plans/'),
            {'name': 'Enterprise'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['slug'], 'enterprise')
        duplicate = self.client.post(
            self.url('subscription-plans/'),
            {'name': 'Enterprise'},
            format='json',
        )
        self.assertEqual(duplicate.status_code, status.HTTP_400_BAD_REQUEST)

    def test_deployment_type_crud_and_slug(self):
        response = self.client.post(
            self.url('deployment-types/'),
            {'name': 'On Premise'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['slug'], 'on-premise')
        plan_id = response.data['id']
        detail = self.client.patch(
            self.url(f'deployment-types/{plan_id}/'),
            {'description': 'Customer-hosted'},
            format='json',
        )
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data['description'], 'Customer-hosted')

    def test_plans_are_tenant_scoped(self):
        SubscriptionPlan.objects.create(
            organization=self.other_organization,
            name='Hidden',
            slug='hidden',
        )
        response = self.client.get(self.url('subscription-plans/'))
        self.assertEqual(response.data['results'], [])


class CustomerApiTests(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.product = self.make_product()
        self.release = self.make_release(product=self.product)

    def create_customer(self, name='Acme Customer', external_id=None):
        payload = {'name': name}
        if external_id is not None:
            payload['external_id'] = external_id
        response = self.client.post(
            self.url('customers/'), payload, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return CustomerAccount.objects.get(pk=response.data['id'])

    def test_external_id_is_unique_per_tenant(self):
        self.create_customer('One', 'C-1')
        response = self.client.post(
            self.url('customers/'),
            {'name': 'Two', 'external_id': 'C-1'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('external_id', response.data['error']['fields'])

    def test_environment_release_must_match_product(self):
        customer = self.create_customer()
        other_product = self.make_product('Other')
        other_release = self.make_release(
            product=other_product, version='9.0', order=90
        )
        response = self.client.post(
            self.url(f'customers/{customer.id}/environments/'),
            {
                'product': str(self.product.id),
                'release': str(other_release.id),
                'name': 'Production',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('release', response.data['error']['fields'])

    def test_environment_cannot_reference_another_tenants_product(self):
        customer = self.create_customer()
        foreign_product = self.make_product(
            'Foreign', organization=self.other_organization
        )
        foreign_release = self.make_release(
            product=foreign_product, version='1.0', order=1
        )
        response = self.client.post(
            self.url(f'customers/{customer.id}/environments/'),
            {
                'product': str(foreign_product.id),
                'release': str(foreign_release.id),
                'name': 'Production',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('product', response.data['error']['fields'])

    def test_only_one_primary_environment_per_customer(self):
        customer = self.create_customer()
        first = self.client.post(
            self.url(f'customers/{customer.id}/environments/'),
            {
                'product': str(self.product.id),
                'release': str(self.release.id),
                'name': 'Production',
                'is_primary': True,
            },
            format='json',
        )
        second = self.client.post(
            self.url(f'customers/{customer.id}/environments/'),
            {
                'product': str(self.product.id),
                'release': str(self.release.id),
                'name': 'Staging',
                'is_primary': True,
            },
            format='json',
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_201_CREATED)
        self.assertFalse(
            CustomerEnvironment.objects.get(pk=first.data['id']).is_primary
        )
        self.assertTrue(
            CustomerEnvironment.objects.get(pk=second.data['id']).is_primary
        )

    def test_environment_is_scoped_to_its_customer(self):
        customer = self.create_customer('One')
        other = self.create_customer('Two')
        response = self.client.post(
            self.url(f'customers/{customer.id}/environments/'),
            {
                'product': str(self.product.id),
                'release': str(self.release.id),
                'name': 'Production',
            },
            format='json',
        )
        environment_id = response.data['id']
        hidden = self.client.get(
            self.url(f'customers/{other.id}/environments/{environment_id}/')
        )
        self.assertEqual(hidden.status_code, status.HTTP_404_NOT_FOUND)


class KnowledgeDocumentTests(KnowledgeApiTestCase):
    def test_agent_can_create_an_article_draft(self):
        self.client.force_authenticate(self.agent)
        document = self.create_article(content='Reset the widget.')
        self.assertEqual(
            document.approval_status, KnowledgeDocument.APPROVAL_DRAFT
        )
        self.assertEqual(
            document.classification, KnowledgeDocument.CLASSIFICATION_INTERNAL
        )
        self.assertEqual(document.active_revision, 1)
        self.assertFalse(document.requires_reupload)
        revision = DocumentRevision.objects.get(document=document)
        self.assertEqual(revision.revision, 1)
        self.assertEqual(revision.extracted_text, 'Reset the widget.')
        self.assertEqual(revision.embedding_model, 'hashing-1536')
        self.assertEqual(revision.embedding_dimensions, 1536)
        self.assertEqual(revision.status, DocumentRevision.STATUS_READY)
        self.assertTrue(revision.chunks.exists())
        self.assertEqual(
            document.content_hash,
            hashlib.sha256(b'Reset the widget.').hexdigest(),
        )

    def test_empty_article_content_is_rejected(self):
        response = self.client.post(
            self.url('knowledge/'),
            {
                'title': 'Empty',
                'file_type': KnowledgeDocument.FILE_TYPE_ARTICLE,
                'content': '',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_whitespace_content_is_rejected_by_the_service(self):
        response = self.client.post(
            self.url('knowledge/'),
            {
                'title': 'Blank',
                'file_type': KnowledgeDocument.FILE_TYPE_ARTICLE,
                'content': '   ',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data['error']['code'], 'validation_error'
        )

    def test_binary_upload_without_an_original_needs_reupload(self):
        response = self.client.post(
            self.url('knowledge/'),
            {'title': 'PDF Guide', 'file_type': 'pdf'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        document = KnowledgeDocument.objects.get(pk=response.data['id'])
        self.assertTrue(document.requires_reupload)
        self.assertEqual(document.revisions.count(), 0)

    def test_approving_the_wrong_revision_is_impossible(self):
        response = self.client.post(
            self.url('knowledge/'),
            {'title': 'PDF Guide', 'file_type': 'pdf'},
            format='json',
        )
        document = KnowledgeDocument.objects.get(pk=response.data['id'])
        self.client.force_authenticate(self.manager)
        approve = self.client.post(
            self.url(f'knowledge/{document.id}/approve/'), format='json'
        )
        self.assertEqual(approve.status_code, status.HTTP_409_CONFLICT)

    def test_agent_cannot_approve_and_manager_can(self):
        document = self.create_article()
        submit = self.client.post(
            self.url(f'knowledge/{document.id}/submit/'), format='json'
        )
        self.assertEqual(submit.status_code, status.HTTP_200_OK)

        self.client.force_authenticate(self.agent)
        denied = self.client.post(
            self.url(f'knowledge/{document.id}/approve/'), format='json'
        )
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)

        document = self.approve(document)
        self.assertEqual(
            document.approval_status, KnowledgeDocument.APPROVAL_APPROVED
        )
        self.assertEqual(document.active_revision, 1)
        self.assertEqual(document.approved_by, self.manager)

    def test_editing_an_approved_document_keeps_the_old_revision_active(self):
        document = self.approve(self.create_article())
        response = self.client.patch(
            self.url(f'knowledge/{document.id}/'),
            {'content': 'Press reset twice.'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        document.refresh_from_db()
        self.assertEqual(document.revision, 2)
        self.assertEqual(document.active_revision, 1)
        self.assertEqual(document.revisions.count(), 2)
        self.assertTrue(
            eligible_documents(self.organization).filter(
                pk=document.pk
            ).exists()
        )

    def test_agent_cannot_edit_an_approved_document(self):
        document = self.approve(self.create_article())
        self.client.force_authenticate(self.agent)
        response = self.client.patch(
            self.url(f'knowledge/{document.id}/'),
            {'content': 'Changed'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_delete_archives_and_withdraws_immediately(self):
        document = self.approve(self.create_article())
        response = self.client.delete(self.url(f'knowledge/{document.id}/'))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        document.refresh_from_db()
        self.assertEqual(
            document.approval_status, KnowledgeDocument.APPROVAL_ARCHIVED
        )
        self.assertIsNone(document.active_revision)
        self.assertFalse(
            eligible_documents(self.organization).filter(
                pk=document.pk
            ).exists()
        )

    def test_archived_documents_cannot_be_edited(self):
        document = self.approve(self.create_article())
        response = self.client.delete(self.url(f'knowledge/{document.id}/'))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        response = self.client.patch(
            self.url(f'knowledge/{document.id}/'),
            {'title': 'New title'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cross_tenant_document_is_404(self):
        document = self.make_document(
            organization=self.other_organization, owner=self.outsider
        )
        response = self.client.get(self.url(f'knowledge/{document.id}/'))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_documents_can_be_filtered_by_status_and_title(self):
        self.create_article('Alpha guide')
        self.create_article('Beta guide')
        response = self.client.get(
            self.url('knowledge/'), {'search': 'alpha'}
        )
        titles = [row['title'] for row in response.data['results']]
        self.assertEqual(titles, ['Alpha guide'])

        response = self.client.get(
            self.url('knowledge/'), {'approval_status': 'draft'}
        )
        self.assertEqual(len(response.data['results']), 2)

    def test_revision_history_and_text_are_readable(self):
        document = self.approve(self.create_article(content='One'))
        self.client.patch(
            self.url(f'knowledge/{document.id}/'),
            {'content': 'Two'},
            format='json',
        )
        response = self.client.get(
            self.url(f'knowledge/{document.id}/revisions/')
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        revisions = [row['revision'] for row in response.data['results']]
        self.assertEqual(revisions, [2, 1])

        detail = self.client.get(
            self.url(f'knowledge/{document.id}/revisions/1/')
        )
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data['extracted_text'], 'One')
        self.assertEqual(detail.data['embedding_dimensions'], 1536)
        self.assertEqual(detail.data['status'], 'ready')
        self.assertEqual(detail.data['page_count'], 1)

    def test_revision_history_is_tenant_scoped(self):
        document = self.make_document(
            organization=self.other_organization, owner=self.outsider
        )
        response = self.client.get(
            self.url(f'knowledge/{document.id}/revisions/')
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class DocumentReleaseRuleTests(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.document = self.make_document()
        self.product = self.make_product()
        self.release_1 = self.make_release(
            product=self.product, version='1.0', order=10
        )
        self.release_2 = self.make_release(
            product=self.product, version='2.0', order=20
        )

    def post_rule(self, **payload):
        return self.client.post(
            self.url(f'knowledge/{self.document.id}/releases/'),
            payload,
            format='json',
        )

    def test_exact_release_rule(self):
        response = self.post_rule(release=str(self.release_1.id))
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            document_applies_to_release(self.document, self.release_1)
        )
        self.assertFalse(
            document_applies_to_release(self.document, self.release_2)
        )

    def test_universal_rule(self):
        response = self.post_rule(is_universal=True)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            document_applies_to_release(self.document, self.release_1)
        )
        self.assertTrue(
            document_applies_to_release(self.document, self.release_2)
        )

    def test_interval_rule(self):
        response = self.post_rule(
            applies_from_release=str(self.release_1.id),
            applies_to_release=str(self.release_2.id),
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        middle = self.make_release(
            product=self.product, version='1.5', order=15
        )
        self.assertTrue(
            document_applies_to_release(self.document, self.release_1)
        )
        self.assertTrue(
            document_applies_to_release(self.document, middle)
        )
        self.assertTrue(
            document_applies_to_release(self.document, self.release_2)
        )

    def test_reversed_interval_is_rejected(self):
        response = self.post_rule(
            applies_from_release=str(self.release_2.id),
            applies_to_release=str(self.release_1.id),
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'applies_to_release', response.data['error']['fields']
        )

    def test_interval_endpoints_must_share_a_product(self):
        other = self.make_release(
            product=self.make_product('Other'), version='9.0', order=90
        )
        response = self.post_rule(
            applies_from_release=str(self.release_1.id),
            applies_to_release=str(other.id),
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_universal_cannot_name_a_release(self):
        response = self.post_rule(
            is_universal=True, release=str(self.release_1.id)
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rule_requires_some_validity(self):
        response = self.post_rule()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_release_rule_is_rejected(self):
        self.post_rule(release=str(self.release_1.id))
        response = self.post_rule(release=str(self.release_1.id))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cross_tenant_release_is_rejected(self):
        foreign_product = self.make_product(
            'Foreign', organization=self.other_organization
        )
        foreign_release = self.make_release(
            product=foreign_product, version='1.0', order=1
        )
        response = self.post_rule(release=str(foreign_release.id))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('release', response.data['error']['fields'])

    def test_rule_can_be_deleted(self):
        rule_id = self.post_rule(release=str(self.release_1.id)).data['id']
        response = self.client.delete(
            self.url(f'knowledge/{self.document.id}/releases/{rule_id}/')
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(self.document.releases.count(), 0)


class CustomerRestrictionTests(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.customer = CustomerAccount.objects.create(
            organization=self.organization, name='Acme Customer'
        )
        self.document = self.make_document(
            classification=KnowledgeDocument.CLASSIFICATION_CUSTOMER
        )

    def post_restriction(self, document=None, customer=None):
        document = document or self.document
        customer = customer or self.customer
        return self.client.post(
            self.url(f'knowledge/{document.id}/customers/'),
            {'customer_account': str(customer.id)},
            format='json',
        )

    def test_restriction_limits_access_to_named_customers(self):
        response = self.post_restriction()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            document_allowed_for_customer(self.document, self.customer)
        )
        other = CustomerAccount.objects.create(
            organization=self.organization, name='Other Customer'
        )
        self.assertFalse(
            document_allowed_for_customer(self.document, other)
        )
        self.assertFalse(
            document_allowed_for_customer(self.document, None)
        )

    def test_internal_documents_cannot_be_customer_restricted(self):
        document = self.make_document(
            classification=KnowledgeDocument.CLASSIFICATION_INTERNAL
        )
        response = self.post_restriction(document=document)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_restriction_is_rejected(self):
        self.post_restriction()
        response = self.post_restriction()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cross_tenant_customer_is_rejected(self):
        foreign_customer = CustomerAccount.objects.create(
            organization=self.other_organization, name='Foreign'
        )
        response = self.post_restriction(customer=foreign_customer)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'customer_account', response.data['error']['fields']
        )

    def test_restriction_can_be_deleted(self):
        rule_id = self.post_restriction().data['id']
        response = self.client.delete(
            self.url(f'knowledge/{self.document.id}/customers/{rule_id}/')
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(
            KnowledgeCustomerRestriction.objects.filter(
                document=self.document
            ).exists()
        )


class EligibilityTests(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.product = self.make_product()
        self.release_1 = self.make_release(
            product=self.product, version='1.0', order=10
        )
        self.release_2 = self.make_release(
            product=self.product, version='2.0', order=20
        )

    def approved_document(self, **overrides):
        document = self.make_document(
            approval_status=KnowledgeDocument.APPROVAL_APPROVED,
            active_revision=1,
            **overrides,
        )
        DocumentRevision.objects.create(
            document=document,
            revision=1,
            file='',
            file_size_bytes=10,
            content_hash=document.content_hash,
            extracted_text='Processed text.',
        )
        return document

    def eligible(self, **kwargs):
        return eligible_documents(self.organization, **kwargs)

    def test_only_approved_active_unexpired_documents_are_eligible(self):
        eligible_doc = self.approved_document(title='Eligible')
        self.make_document(title='Draft')
        self.make_document(
            title='Expired',
            approval_status=KnowledgeDocument.APPROVAL_APPROVED,
            active_revision=1,
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        self.make_document(
            title='Archived',
            approval_status=KnowledgeDocument.APPROVAL_ARCHIVED,
        )
        self.make_document(
            title='No active revision',
            approval_status=KnowledgeDocument.APPROVAL_APPROVED,
            active_revision=None,
        )
        titles = set(self.eligible().values_list('title', flat=True))
        self.assertEqual(titles, {eligible_doc.title})

    def test_inactive_organization_disables_eligibility(self):
        self.approved_document()
        Organization.objects.filter(pk=self.organization.pk).update(
            is_active=False
        )
        self.assertFalse(self.eligible().exists())

    def test_document_without_rules_applies_to_every_release(self):
        document = self.approved_document()
        self.assertTrue(
            self.eligible(release=self.release_1).filter(pk=document.pk).exists()
        )
        self.assertTrue(
            self.eligible(release=self.release_2).filter(pk=document.pk).exists()
        )
        self.assertTrue(self.eligible().filter(pk=document.pk).exists())

    def test_exact_release_rule_filters_other_releases(self):
        document = self.approved_document()
        KnowledgeDocumentRelease.objects.create(
            document=document, release=self.release_1
        )
        self.assertTrue(
            self.eligible(release=self.release_1).filter(pk=document.pk).exists()
        )
        self.assertFalse(
            self.eligible(release=self.release_2).filter(pk=document.pk).exists()
        )
        self.assertFalse(self.eligible().filter(pk=document.pk).exists())

    def test_interval_rule_uses_release_order_not_version_text(self):
        document = self.approved_document()
        KnowledgeDocumentRelease.objects.create(
            document=document,
            applies_from_release=self.release_1,
            applies_to_release=self.release_2,
        )
        middle = self.make_release(
            product=self.product, version='1.5', order=15
        )
        too_new = self.make_release(
            product=self.product, version='3.0', order=30
        )
        too_old = self.make_release(
            product=self.product, version='0.9', order=5
        )
        self.assertTrue(
            self.eligible(release=self.release_1).filter(pk=document.pk).exists()
        )
        self.assertTrue(
            self.eligible(release=middle).filter(pk=document.pk).exists()
        )
        self.assertTrue(
            self.eligible(release=self.release_2).filter(pk=document.pk).exists()
        )
        self.assertFalse(
            self.eligible(release=too_new).filter(pk=document.pk).exists()
        )
        self.assertFalse(
            self.eligible(release=too_old).filter(pk=document.pk).exists()
        )

    def test_interval_without_end_applies_upward(self):
        document = self.approved_document()
        KnowledgeDocumentRelease.objects.create(
            document=document, applies_from_release=self.release_1
        )
        newer = self.make_release(
            product=self.product, version='5.0', order=50
        )
        self.assertTrue(
            self.eligible(release=self.release_2).filter(pk=document.pk).exists()
        )
        self.assertTrue(
            self.eligible(release=newer).filter(pk=document.pk).exists()
        )

    def test_universal_rule_applies_everywhere(self):
        document = self.approved_document()
        KnowledgeDocumentRelease.objects.create(
            document=document, is_universal=True
        )
        self.assertTrue(
            self.eligible(release=self.release_1).filter(pk=document.pk).exists()
        )
        self.assertTrue(self.eligible().filter(pk=document.pk).exists())

    def test_customer_visible_filter(self):
        customer_doc = self.approved_document(
            title='Customer',
            classification=KnowledgeDocument.CLASSIFICATION_CUSTOMER,
        )
        self.approved_document(
            title='Internal',
            classification=KnowledgeDocument.CLASSIFICATION_INTERNAL,
        )
        titles = set(
            self.eligible(customer_visible_only=True).values_list(
                'title', flat=True
            )
        )
        self.assertEqual(titles, {customer_doc.title})

    def test_customer_restriction_filters_documents(self):
        document = self.approved_document(
            classification=KnowledgeDocument.CLASSIFICATION_CUSTOMER
        )
        customer = CustomerAccount.objects.create(
            organization=self.organization, name='Allowed'
        )
        other = CustomerAccount.objects.create(
            organization=self.organization, name='Denied'
        )
        KnowledgeCustomerRestriction.objects.create(
            document=document, customer_account=customer
        )
        self.assertTrue(
            self.eligible(customer_account=customer)
            .filter(pk=document.pk)
            .exists()
        )
        self.assertFalse(
            self.eligible(customer_account=other)
            .filter(pk=document.pk)
            .exists()
        )
        self.assertFalse(
            self.eligible().filter(pk=document.pk).exists()
        )

    def test_document_is_eligible_helper_matches_queryset(self):
        document = self.approved_document()
        self.assertTrue(
            document.is_eligible()
        )
        self.assertTrue(
            self.eligible().filter(pk=document.pk).exists()
        )
