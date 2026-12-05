"""Tests for the shared hybrid retrieval service and search endpoint."""

from __future__ import annotations

from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from .models import (
    CustomerAccount,
    KnowledgeCustomerRestriction,
    KnowledgeDocument,
    KnowledgeDocumentRelease,
)
from .retrieval import search_knowledge
from .tests import KnowledgeApiTestCase

RETRIEVAL_OVERRIDES = {
    'EMBEDDING_PROVIDER': 'hashing',
    'RETRIEVAL_VECTOR_ENABLED': True,
    'RETRIEVAL_CANDIDATES': 20,
    'RETRIEVAL_FINAL_LIMIT': 5,
    'RETRIEVAL_VECTOR_CANDIDATES': 500,
}


class RetrievalTestBase(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.override = override_settings(**RETRIEVAL_OVERRIDES)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        super().tearDown()

    def published(self, title, content, **overrides):
        document = self.create_article(title=title, content=content)
        for field, value in overrides.items():
            setattr(document, field, value)
        if overrides:
            document.save()
        return self.approve(document)

    def search(self, query, **params):
        payload = {'q': query}
        payload.update(params)
        return self.client.get(self.url('knowledge/search/'), payload)

    def ids(self, response):
        return [row['document_id'] for row in response.data['results']]

    def strategies(self, response):
        return {
            strategy
            for row in response.data['results']
            for strategy in row['strategies']
        }


class RetrievalApiTests(RetrievalTestBase):
    def test_exact_identifier_is_found(self):
        document = self.published(
            'Payment errors',
            'When checkout fails, error ERR-4421 appears in the browser '
            'console. Collect the request id before escalating.',
        )
        self.client.force_authenticate(self.agent)
        response = self.search('ERR-4421')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(str(document.id), self.ids(response))
        self.assertIn('identifier', self.strategies(response))

    def test_full_text_query_returns_source_location(self):
        document = self.published(
            'Reset guide',
            '# Service reset\n\nHold the reset button for ten seconds.',
        )
        self.client.force_authenticate(self.agent)
        response = self.search('reset button')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        row = response.data['results'][0]
        self.assertEqual(row['document_id'], str(document.id))
        self.assertEqual(row['section_title'], 'Service reset')
        self.assertIsNotNone(row['chunk_id'])
        self.assertIsNotNone(row['page_number'])
        self.assertGreater(row['score'], 0)

    def test_drafts_and_archived_documents_are_excluded(self):
        draft = self.create_article(
            title='Draft reset', content='Reset button draft text.'
        )
        archived = self.published(
            'Archived reset', 'Reset button archived text.'
        )
        self.client.force_authenticate(self.manager)
        self.client.post(self.url(f'knowledge/{archived.id}/archive/'))
        self.client.force_authenticate(self.agent)
        response = self.search('reset button')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned = self.ids(response)
        self.assertNotIn(str(draft.id), returned)
        self.assertNotIn(str(archived.id), returned)

    def test_expired_documents_are_excluded(self):
        document = self.published(
            'Expiring reset', 'Reset button expires soon.'
        )
        KnowledgeDocument.objects.filter(pk=document.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.client.force_authenticate(self.agent)
        response = self.search('reset button')
        self.assertNotIn(str(document.id), self.ids(response))

    def test_released_documents_respect_order_intervals(self):
        product = self.make_product('Widget')
        first = self.make_release(product, version='1.0', order=10)
        second = self.make_release(product, version='2.0', order=20)
        third = self.make_release(product, version='3.0', order=30)
        document = self.published(
            'Versioned reset', 'Reset button for version two only.'
        )
        KnowledgeDocumentRelease.objects.create(
            document=document,
            applies_from_release=first,
            applies_to_release=second,
        )
        self.client.force_authenticate(self.agent)
        self.assertIn(
            str(document.id), self.ids(self.search('reset button', release=first.id))
        )
        self.assertIn(
            str(document.id), self.ids(self.search('reset button', release=second.id))
        )
        self.assertNotIn(
            str(document.id), self.ids(self.search('reset button', release=third.id))
        )

    def test_customer_restrictions_and_audience_are_enforced(self):
        customer_a = CustomerAccount.objects.create(
            organization=self.organization, name='Customer A'
        )
        customer_b = CustomerAccount.objects.create(
            organization=self.organization, name='Customer B'
        )
        internal = self.published(
            'Internal reset', 'Reset button internal runbook.'
        )
        customer_doc = self.published(
            'Customer reset',
            'Reset button customer instructions.',
            classification=KnowledgeDocument.CLASSIFICATION_CUSTOMER,
        )
        KnowledgeCustomerRestriction.objects.create(
            document=customer_doc, customer_account=customer_a
        )
        self.client.force_authenticate(self.agent)

        unrestricted = self.ids(self.search('reset button'))
        self.assertIn(str(internal.id), unrestricted)
        self.assertNotIn(str(customer_doc.id), unrestricted)

        allowed = self.ids(
            self.search('reset button', customer=customer_a.id)
        )
        self.assertIn(str(customer_doc.id), allowed)

        denied = self.ids(
            self.search('reset button', customer=customer_b.id)
        )
        self.assertNotIn(str(customer_doc.id), denied)

        customer_view = self.ids(
            self.search('reset button', audience='customer')
        )
        self.assertNotIn(str(internal.id), customer_view)

    def test_cross_tenant_search_is_not_possible(self):
        self.client.force_authenticate(self.outsider)
        response = self.search('reset button')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error']['code'], 'not_found')

    def test_release_from_another_tenant_is_rejected(self):
        foreign_release = self.make_release(
            self.make_product('Foreign', organization=self.other_organization),
            version='9.0',
            order=10,
        )
        self.client.force_authenticate(self.agent)
        response = self.search('reset', release=foreign_release.id)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error']['code'], 'validation_error')
        self.assertIn('release', response.data['error']['fields'])

    def test_diagnostics_require_a_manager(self):
        self.published('Reset guide', 'Reset button details.')
        self.client.force_authenticate(self.agent)
        denied = self.search('reset button', diagnostics='true')
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(denied.data['error']['code'], 'permission_denied')

        self.client.force_authenticate(self.manager)
        allowed = self.search('reset button', diagnostics='true')
        self.assertEqual(allowed.status_code, status.HTTP_200_OK)
        self.assertIn('diagnostics', allowed.data)
        self.assertGreaterEqual(allowed.data['diagnostics']['returned'], 1)

    def test_short_and_empty_queries_are_rejected(self):
        self.client.force_authenticate(self.agent)
        for query in ('', 'a'):
            response = self.search(query)
            self.assertEqual(
                response.status_code, status.HTTP_400_BAD_REQUEST
            )

    def test_results_are_deduplicated_and_bounded(self):
        sentence = 'Reset the widget and verify the service status. '
        document = self.published('Long reset', sentence * 80)
        self.client.force_authenticate(self.agent)
        response = self.search('reset widget service', limit=20)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = response.data['results']
        self.assertLessEqual(len(rows), 20)
        chunk_ids = [row['chunk_id'] for row in rows]
        self.assertEqual(len(chunk_ids), len(set(chunk_ids)))
        texts = [row['text'].strip().lower() for row in rows]
        self.assertEqual(len(texts), len(set(texts)))
        self.assertTrue(all(row['document_id'] == str(document.id) for row in rows))


class RetrievalServiceTests(RetrievalTestBase):
    def test_service_is_tenant_scoped_and_accepts_limit(self):
        self.published('Reset guide', 'Reset button details.')
        result = search_knowledge(
            self.organization, 'reset button', limit=1
        )
        self.assertEqual(len(result.evidence), 1)
        self.assertEqual(result.evidence[0].title, 'Reset guide')
        self.assertIsNone(result.diagnostics)

    def test_service_returns_diagnostics_when_asked(self):
        self.published('Reset guide', 'Reset button details.')
        result = search_knowledge(
            self.organization, 'reset button', include_diagnostics=True
        )
        self.assertIsNotNone(result.diagnostics)
        self.assertIn('elapsed_ms', result.diagnostics)
        self.assertGreaterEqual(result.diagnostics['returned'], 1)

    def test_vector_failure_degrades_to_lexical_search(self):
        self.published('Reset guide', 'Reset button details.')
        with override_settings(EMBEDDING_PROVIDER='missing-provider'):
            result = search_knowledge(
                self.organization,
                'reset button',
                include_diagnostics=True,
            )
        self.assertGreaterEqual(len(result.evidence), 1)
        self.assertEqual(
            result.diagnostics.get('vector_error'),
            'embedding_not_configured',
        )
