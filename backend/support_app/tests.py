"""Tests for support cases, draft generation, citations and feedback."""

from __future__ import annotations

import json
from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from knowledge_app.models import (
    CustomerAccount,
    CustomerEnvironment,
    KnowledgeDocument,
    Product,
    Release,
)
from knowledge_app.tests import KnowledgeApiTestCase

from .generation import (
    discover_interrupted_drafts,
    evaluate_claim_support,
    parse_generation_output,
)
from .models import (
    CaseMessage,
    Draft,
    KnowledgeGap,
    Macro,
    SavedAnswer,
    SupportCase,
)
from .providers import GenerationOutput

SETTINGS = {
    'EMBEDDING_PROVIDER': 'hashing',
    'GENERATION_PROVIDER': 'deterministic',
    'RETRIEVAL_VECTOR_ENABLED': True,
    'RETRIEVAL_CANDIDATES': 20,
    'RETRIEVAL_FINAL_LIMIT': 5,
    'RETRIEVAL_VECTOR_CANDIDATES': 500,
}


class SupportTestBase(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.override = override_settings(**SETTINGS)
        self.override.enable()
        self.product = self.make_product('Widget')
        self.release = self.make_release(
            product=self.product, version='2.0', order=20
        )
        self.customer = CustomerAccount.objects.create(
            organization=self.organization, name='Acme Customer'
        )
        self.environment = CustomerEnvironment.objects.create(
            customer_account=self.customer,
            product=self.product,
            release=self.release,
            name='Production',
        )

    def tearDown(self):
        self.override.disable()
        super().tearDown()

    def publish(self, title, content, classification=None):
        document = self.create_article(title=title, content=content)
        if classification:
            KnowledgeDocument.objects.filter(pk=document.pk).update(
                classification=classification
            )
            document.refresh_from_db()
        return self.approve(document)

    def create_case(self, title='Cannot reset widget', **payload):
        values = {
            'title': title,
            'customer_account': str(self.customer.id),
            'customer_environment': str(self.environment.id),
        }
        values.update(payload)
        response = self.client.post(self.url('cases/'), values, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return SupportCase.objects.get(pk=response.data['id'])

    def add_message(self, case, content, visible=True):
        response = self.client.post(
            self.url(f'cases/{case.id}/messages/'),
            {'content': content, 'is_customer_visible': visible},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return CaseMessage.objects.get(pk=response.data['id'])

    def generate(self, case, draft_type='customer_reply', **payload):
        values = {'draft_type': draft_type}
        values.update(payload)
        return self.client.post(
            self.url(f'cases/{case.id}/drafts/'), values, format='json'
        )


class CaseApiTests(SupportTestBase):
    def test_create_case_assigns_agent_and_lists_it(self):
        case = self.create_case()
        self.assertEqual(case.agent, self.owner)
        self.assertEqual(case.organization, self.organization)
        response = self.client.get(self.url('cases/'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['results'][0]['id'], str(case.id))

    def test_agent_can_manage_cases(self):
        self.client.force_authenticate(self.agent)
        case = self.create_case(title='Agent case')
        self.assertEqual(case.agent, self.agent)
        response = self.client.patch(
            self.url(f'cases/{case.id}/'),
            {'status': 'waiting_on_customer'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        case.refresh_from_db()
        self.assertEqual(case.status, SupportCase.STATUS_WAITING)

    def test_environment_must_belong_to_customer(self):
        other = CustomerAccount.objects.create(
            organization=self.organization, name='Other customer'
        )
        response = self.client.post(
            self.url('cases/'),
            {
                'title': 'Mismatch',
                'customer_account': str(other.id),
                'customer_environment': str(self.environment.id),
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'customer_environment', response.data['error']['fields']
        )

    def test_cross_tenant_environment_is_rejected(self):
        foreign_customer = CustomerAccount.objects.create(
            organization=self.other_organization, name='Foreign'
        )
        foreign_product = Product.objects.create(
            organization=self.other_organization,
            name='Foreign Product',
            slug='foreign-product',
        )
        foreign_release = Release.objects.create(
            product=foreign_product,
            version='1.0',
            release_order=10,
        )
        foreign_environment = CustomerEnvironment.objects.create(
            customer_account=foreign_customer,
            product=foreign_product,
            release=foreign_release,
            name='Foreign env',
        )
        response = self.client.post(
            self.url('cases/'),
            {
                'title': 'Foreign environment',
                'customer_account': str(self.customer.id),
                'customer_environment': str(foreign_environment.id),
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'customer_environment', response.data['error']['fields']
        )

    def test_cross_tenant_customer_is_rejected(self):
        foreign = CustomerAccount.objects.create(
            organization=self.other_organization, name='Foreign'
        )
        response = self.client.post(
            self.url('cases/'),
            {'title': 'Foreign', 'customer_account': str(foreign.id)},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cross_tenant_case_is_404(self):
        foreign_customer = CustomerAccount.objects.create(
            organization=self.other_organization, name='Foreign customer'
        )
        foreign = SupportCase.objects.create(
            organization=self.other_organization,
            customer_account=foreign_customer,
            title='Foreign case',
        )
        response = self.client.get(self.url(f'cases/{foreign.id}/'))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_message_audience_flag_is_preserved(self):
        case = self.create_case()
        self.add_message(case, 'Customer question', visible=True)
        internal = self.add_message(case, 'Premium plan note', visible=False)
        self.assertFalse(internal.is_customer_visible)
        response = self.client.get(self.url(f'cases/{case.id}/messages/'))
        audiences = [
            row['is_customer_visible'] for row in response.data['results']
        ]
        self.assertEqual(audiences, [True, False])


class DraftGenerationTests(SupportTestBase):
    def setUp(self):
        super().setUp()
        self.document = self.publish(
            'Widget reset guide',
            'Hold the reset button for ten seconds to reset the widget.',
            classification=KnowledgeDocument.CLASSIFICATION_CUSTOMER,
        )
        self.case = self.create_case()
        self.add_message(self.case, 'How do I reset the widget?')

    def test_customer_reply_has_valid_citations_and_metadata(self):
        response = self.generate(self.case)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        data = response.data
        self.assertEqual(data['draft_type'], Draft.TYPE_CUSTOMER_REPLY)
        self.assertEqual(data['status'], Draft.STATUS_COMPLETE)
        self.assertEqual(data['provider_outcome'], 'complete')
        self.assertEqual(data['generation_model'], 'deterministic-draft-v1')
        self.assertEqual(len(data['citations']), 1)
        self.assertEqual(data['citations'][0]['document_id'], str(self.document.id))
        self.assertEqual(data['citations'][0]['citation_number'], 1)
        self.assertTrue(data['claims'][0]['supported'])
        self.assertEqual(data['claims'][0]['citation_numbers'], [1])
        self.assertFalse(data['escalation_needed'])
        self.assertEqual(data['warnings'], [])
        draft = Draft.objects.get(pk=data['id'])
        self.assertEqual(draft.evidence_snapshot[0]['document_id'], str(self.document.id))
        self.assertEqual(draft.generation_tokens_input, 0)
        self.assertIsNotNone(draft.generation_latency_ms)
        self.assertIsNotNone(draft.retrieval_latency_ms)

    def test_customer_reply_never_uses_internal_evidence(self):
        internal = self.publish(
            'Internal escalation runbook',
            'Internal only: escalate widget resets to the platform team.',
            classification=KnowledgeDocument.CLASSIFICATION_INTERNAL,
        )
        response = self.generate(self.case)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        cited = {row['document_id'] for row in response.data['citations']}
        self.assertNotIn(str(internal.id), cited)
        self.assertIn(str(self.document.id), cited)

    def test_internal_notes_can_use_internal_evidence(self):
        internal = self.publish(
            'Internal escalation runbook',
            'Internal only: escalate widget resets to the platform team.',
            classification=KnowledgeDocument.CLASSIFICATION_INTERNAL,
        )
        response = self.generate(
            self.case,
            draft_type='internal_notes',
            question='escalate platform team',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        cited = {row['document_id'] for row in response.data['citations']}
        self.assertIn(str(internal.id), cited)

    def test_no_evidence_returns_clarifying_escalation(self):
        self.client.force_authenticate(self.manager)
        self.client.post(
            self.url(f'knowledge/{self.document.id}/archive/'), format='json'
        )
        self.client.force_authenticate(self.owner)
        case = self.create_case(title='Billing question')
        self.add_message(case, 'Why was I charged twice for something unrelated?')
        response = self.generate(case)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['escalation_needed'])
        self.assertIn('No eligible knowledge', response.data['escalation_reason'])
        self.assertEqual(response.data['citations'], [])
        self.assertTrue(response.data['clarifying_questions'])
        self.assertEqual(response.data['status'], Draft.STATUS_COMPLETE)

    def test_idempotency_key_reuses_the_same_draft(self):
        first = self.client.post(
            self.url(f'cases/{self.case.id}/drafts/'),
            {'draft_type': 'customer_reply'},
            format='json',
            HTTP_IDEMPOTENCY_KEY='draft-key-1',
        )
        second = self.client.post(
            self.url(f'cases/{self.case.id}/drafts/'),
            {'draft_type': 'customer_reply'},
            format='json',
            HTTP_IDEMPOTENCY_KEY='draft-key-1',
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(first.data['id'], second.data['id'])
        self.assertEqual(Draft.objects.filter(case=self.case).count(), 1)

    def test_idempotency_key_cannot_cross_cases(self):
        self.client.post(
            self.url(f'cases/{self.case.id}/drafts/'),
            {'draft_type': 'customer_reply'},
            format='json',
            HTTP_IDEMPOTENCY_KEY='shared-key',
        )
        other_case = self.create_case(title='Other case')
        response = self.client.post(
            self.url(f'cases/{other_case.id}/drafts/'),
            {'draft_type': 'customer_reply'},
            format='json',
            HTTP_IDEMPOTENCY_KEY='shared-key',
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data['error']['code'], 'conflict')

    def test_generation_release_must_belong_to_case_product(self):
        other_product = self.make_product('Other')
        other_release = self.make_release(
            product=other_product, version='9.0', order=90
        )
        response = self.generate(
            self.case, release=str(other_release.id)
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('release', response.data['error']['fields'])

    def test_generation_release_is_org_scoped(self):
        foreign_product = Product.objects.create(
            organization=self.other_organization,
            name='Foreign',
            slug='foreign',
        )
        foreign_release = Release.objects.create(
            product=foreign_product,
            version='1.0',
            release_order=10,
        )
        response = self.generate(
            self.case, release=str(foreign_release.id)
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('release', response.data['error']['fields'])

    def test_generation_accepts_release_for_case_product(self):
        response = self.generate(
            self.case, release=str(self.release.id)
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_versions_increment_per_case(self):
        first = self.generate(self.case)
        second = self.generate(self.case, draft_type='internal_notes')
        self.assertEqual(first.data['version'], 1)
        self.assertEqual(second.data['version'], 2)

    def test_agent_can_edit_a_draft(self):
        draft_id = self.generate(self.case).data['id']
        response = self.client.patch(
            self.url(f'cases/{self.case.id}/drafts/{draft_id}/'),
            {'content': 'Edited reply with the correct steps.'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_edited'])
        self.assertEqual(
            response.data['content'], 'Edited reply with the correct steps.'
        )

    def test_export_contains_sources_but_not_internal_notes(self):
        self.add_message(self.case, 'Internal note: premium plan.', visible=False)
        draft_id = self.generate(self.case).data['id']
        response = self.client.get(
            self.url(f'cases/{self.case.id}/drafts/{draft_id}/export/')
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.content.decode()
        self.assertIn('Sources:', body)
        self.assertIn('Widget reset guide', body)
        self.assertNotIn('premium plan', body)

    def test_feedback_categories_are_recorded(self):
        draft_id = self.generate(self.case).data['id']
        for feedback_type in (
            'wrong_version',
            'missing_evidence',
            'incorrect_answer',
            'outdated_source',
            'tone_preference',
        ):
            response = self.client.post(
                self.url(
                    f'cases/{self.case.id}/drafts/{draft_id}/feedback/'
                ),
                {
                    'feedback_type': feedback_type,
                    'comment': f'Issue: {feedback_type}',
                },
                format='json',
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        draft = Draft.objects.get(pk=draft_id)
        self.assertEqual(draft.feedback.count(), 5)

    def test_feedback_accepts_same_tenant_knowledge_gap(self):
        gap = KnowledgeGap.objects.create(
            organization=self.organization,
            title='Missing reset docs',
            description='No reset documentation.',
            created_by=self.owner,
        )
        draft_id = self.generate(self.case).data['id']
        response = self.client.post(
            self.url(f'cases/{self.case.id}/drafts/{draft_id}/feedback/'),
            {
                'feedback_type': 'missing_evidence',
                'comment': 'Missing reset steps.',
                'knowledge_gap': str(gap.id),
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['knowledge_gap'], gap.id)

    def test_feedback_rejects_cross_tenant_knowledge_gap(self):
        foreign_gap = KnowledgeGap.objects.create(
            organization=self.other_organization,
            title='Foreign gap',
            description='Hidden',
            created_by=self.outsider,
        )
        draft_id = self.generate(self.case).data['id']
        response = self.client.post(
            self.url(f'cases/{self.case.id}/drafts/{draft_id}/feedback/'),
            {
                'feedback_type': 'missing_evidence',
                'comment': 'Missing reset steps.',
                'knowledge_gap': str(foreign_gap.id),
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'knowledge_gap', response.data['error']['fields']
        )

    def test_archiving_a_source_warns_on_the_draft(self):
        draft_id = self.generate(self.case).data['id']
        self.client.force_authenticate(self.manager)
        self.client.post(
            self.url(f'knowledge/{self.document.id}/archive/'), format='json'
        )
        self.client.force_authenticate(self.owner)
        response = self.client.get(
            self.url(f'cases/{self.case.id}/drafts/{draft_id}/')
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        reasons = [row['reason'] for row in response.data['warnings']]
        self.assertIn('withdrawn', reasons)

    def test_provider_failure_is_persisted_as_a_terminal_outcome(self):
        with override_settings(
            GENERATION_PROVIDER='openai', OPENAI_API_KEY=''
        ):
            response = self.generate(self.case)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['status'], Draft.STATUS_FAILED)
        self.assertEqual(
            response.data['error_code'], 'generation_not_configured'
        )
        self.assertTrue(response.data['escalation_needed'])

    def test_history_audience_is_separated(self):
        self.add_message(self.case, 'Secret internal note.', visible=False)
        captured = {}

        class CapturingProvider:
            model = 'capturing'

            def generate(self, generation_input):
                captured[generation_input.draft_type] = list(
                    generation_input.history
                )
                return GenerationOutput(
                    text=json.dumps(
                        {
                            'draft': 'ok',
                            'claims': [],
                            'clarifying_questions': [],
                            'escalation': {'needed': False, 'reason': ''},
                        }
                    ),
                    model='capturing',
                )

        with patch(
            'support_app.generation.get_generator',
            return_value=CapturingProvider(),
        ):
            self.generate(self.case, draft_type='customer_reply')
            self.generate(self.case, draft_type='internal_notes')

        customer_text = [item.content for item in captured['customer_reply']]
        internal_text = [item.content for item in captured['internal_notes']]
        self.assertNotIn('Secret internal note.', customer_text)
        self.assertIn('Secret internal note.', internal_text)

    def test_invalid_citation_numbers_are_dropped_and_reported(self):
        class InvalidCitationProvider:
            model = 'invalid'

            def generate(self, generation_input):
                return GenerationOutput(
                    text=json.dumps(
                        {
                            'draft': 'Claim that cannot be supported.',
                            'claims': [
                                {'text': 'A claim', 'citations': [99]}
                            ],
                            'clarifying_questions': [],
                            'escalation': {'needed': False, 'reason': ''},
                        }
                    ),
                    model='invalid',
                )

        with patch(
            'support_app.generation.get_generator',
            return_value=InvalidCitationProvider(),
        ):
            response = self.generate(self.case)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['citations'], [])
        claim = response.data['claims'][0]
        self.assertEqual(claim['citation_numbers'], [])
        self.assertEqual(claim['invalid_citation_numbers'], [99])
        self.assertFalse(claim['supported'])


class ReusableAnswerTests(SupportTestBase):
    def setUp(self):
        super().setUp()
        self.document = self.publish(
            'Widget reset guide',
            'Hold the reset button for ten seconds to reset the widget.',
            classification=KnowledgeDocument.CLASSIFICATION_CUSTOMER,
        )
        self.case = self.create_case()
        self.add_message(self.case, 'How do I reset the widget?')
        self.draft_id = self.generate(self.case).data['id']

    def test_save_draft_as_saved_answer_with_dependencies(self):
        response = self.client.post(
            self.url('saved-answers/'),
            {
                'draft': self.draft_id,
                'title': 'Widget reset',
                'question_pattern': 'How do I reset the widget?',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        answer = SavedAnswer.objects.get(pk=response.data['id'])
        self.assertEqual(answer.dependencies.count(), 1)
        dependency = answer.dependencies.get()
        self.assertEqual(dependency.document_id, self.document.id)
        self.assertEqual(answer.review_status, SavedAnswer.REVIEW_CURRENT)

    def test_save_draft_as_macro(self):
        response = self.client.post(
            self.url('macros/'),
            {
                'draft': self.draft_id,
                'shortcode': 'widget-reset',
                'title': 'Widget reset',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        macro = Macro.objects.get(pk=response.data['id'])
        self.assertEqual(macro.dependencies.count(), 1)

    def test_duplicate_macro_shortcode_is_rejected(self):
        payload = {
            'draft': self.draft_id,
            'shortcode': 'widget-reset',
            'title': 'Widget reset',
        }
        self.client.post(self.url('macros/'), payload, format='json')
        response = self.client.post(self.url('macros/'), payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_review_status_can_be_updated(self):
        created = self.client.post(
            self.url('saved-answers/'),
            {'draft': self.draft_id, 'title': 'Widget reset'},
            format='json',
        ).data
        response = self.client.patch(
            self.url(f'saved-answers/{created["id"]}/'),
            {'review_status': 'outdated'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['review_status'], 'outdated')

    def test_saved_answer_and_macro_are_tenant_scoped(self):
        answer = SavedAnswer.objects.create(
            organization=self.other_organization,
            title='Foreign answer',
            question_pattern='q',
            answer_template='a',
            created_by=self.outsider,
        )
        macro = Macro.objects.create(
            organization=self.other_organization,
            shortcode='foreign-macro',
            title='Foreign macro',
            content='a',
            created_by=self.outsider,
        )
        self.assertEqual(
            self.client.get(self.url(f'saved-answers/{answer.id}/')).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.get(self.url(f'macros/{macro.id}/')).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_draft_cannot_be_saved_across_tenants(self):
        foreign_case = SupportCase.objects.create(
            organization=self.other_organization,
            customer_account=self.customer,
            title='Foreign case',
        )
        foreign_draft = Draft.objects.create(
            case=foreign_case,
            version=1,
            draft_type=Draft.TYPE_CUSTOMER_REPLY,
            content='Foreign draft',
            status=Draft.STATUS_COMPLETE,
            created_by=self.outsider,
        )
        response = self.client.post(
            self.url('saved-answers/'),
            {'draft': str(foreign_draft.id), 'title': 'Leak'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class KnowledgeGapApiTests(SupportTestBase):
    def setUp(self):
        super().setUp()
        self.document = self.make_document(title='Widget reset guide')

    def post_gap(self, **payload):
        values = {
            'title': 'Missing reset documentation',
            'description': 'Agents cannot find the factory reset steps.',
            'question_patterns': ['factory reset'],
        }
        values.update(payload)
        return self.client.post(
            self.url('knowledge-gaps/'), values, format='json'
        )

    def test_permitted_references_and_server_owned_fields(self):
        response = self.post_gap(
            affected_product=str(self.product.id),
            affected_releases=[str(self.release.id)],
            assigned_to=str(self.agent.id),
            resolved_by_document=str(self.document.id),
            organization=str(self.other_organization.id),
            created_by=str(self.outsider.id),
            status=KnowledgeGap.STATUS_RESOLVED,
            resolved_at='2020-01-01T00:00:00Z',
            created_at='2020-01-01T00:00:00Z',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        gap = KnowledgeGap.objects.get(pk=response.data['id'])
        self.assertEqual(gap.organization, self.organization)
        self.assertEqual(gap.created_by, self.owner)
        self.assertEqual(gap.status, KnowledgeGap.STATUS_IDENTIFIED)
        self.assertIsNone(gap.resolved_at)
        self.assertGreater(
            gap.created_at, timezone.now() - timedelta(minutes=1)
        )
        self.assertEqual(gap.affected_product, self.product)
        self.assertEqual(gap.affected_releases, [str(self.release.id)])
        self.assertEqual(gap.assigned_to, self.agent)
        self.assertEqual(gap.resolved_by_document, self.document)

    def test_affected_releases_accepts_single_product_without_product_ref(self):
        response = self.post_gap(
            affected_releases=[str(self.release.id)]
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        gap = KnowledgeGap.objects.get(pk=response.data['id'])
        self.assertEqual(gap.affected_releases, [str(self.release.id)])

    def test_cross_tenant_product_is_rejected(self):
        foreign_product = Product.objects.create(
            organization=self.other_organization,
            name='Foreign',
            slug='foreign',
        )
        response = self.post_gap(
            affected_product=str(foreign_product.id)
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'affected_product', response.data['error']['fields']
        )

    def test_cross_tenant_release_in_affected_releases_is_rejected(self):
        foreign_product = Product.objects.create(
            organization=self.other_organization,
            name='Foreign',
            slug='foreign',
        )
        foreign_release = Release.objects.create(
            product=foreign_product,
            version='1.0',
            release_order=10,
        )
        response = self.post_gap(
            affected_product=str(self.product.id),
            affected_releases=[str(foreign_release.id)],
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'affected_releases', response.data['error']['fields']
        )

    def test_affected_release_must_belong_to_affected_product(self):
        other_product = self.make_product('Other')
        other_release = self.make_release(
            product=other_product, version='9.0', order=90
        )
        response = self.post_gap(
            affected_product=str(self.product.id),
            affected_releases=[str(other_release.id)],
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'affected_releases', response.data['error']['fields']
        )

    def test_affected_releases_must_share_a_product_without_product_ref(self):
        other_product = self.make_product('Other')
        other_release = self.make_release(
            product=other_product, version='9.0', order=90
        )
        response = self.post_gap(
            affected_releases=[
                str(self.release.id),
                str(other_release.id),
            ]
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'affected_releases', response.data['error']['fields']
        )

    def test_invalid_affected_release_uuid_is_rejected(self):
        response = self.post_gap(affected_releases=['not-a-uuid'])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'affected_releases', response.data['error']['fields']
        )

    def test_non_member_assignee_is_rejected(self):
        response = self.post_gap(assigned_to=str(self.outsider.id))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('assigned_to', response.data['error']['fields'])

    def test_cross_tenant_resolving_document_is_rejected(self):
        foreign_document = self.make_document(
            organization=self.other_organization,
            owner=self.outsider,
        )
        response = self.post_gap(
            resolved_by_document=str(foreign_document.id)
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(
            'resolved_by_document', response.data['error']['fields']
        )

    def test_list_is_tenant_scoped(self):
        KnowledgeGap.objects.create(
            organization=self.other_organization,
            title='Foreign gap',
            description='Hidden',
            created_by=self.outsider,
        )
        self.post_gap(title='Visible gap')
        response = self.client.get(self.url('knowledge-gaps/'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        titles = [row['title'] for row in response.data['results']]
        self.assertEqual(titles, ['Visible gap'])


class GenerationUnitTests(SupportTestBase):
    def test_parser_degrades_to_plain_text(self):
        parsed = parse_generation_output('plain answer without json')
        self.assertEqual(parsed.draft, 'plain answer without json')
        self.assertEqual(parsed.outcome, 'unparsed')

    def test_parser_reads_typed_payload(self):
        parsed = parse_generation_output(
            '```json\n{"draft":"Hello","claims":[],'
            '"clarifying_questions":["Which version?"],'
            '"escalation":{"needed":true,"reason":"Missing evidence"}}\n```'
        )
        self.assertEqual(parsed.draft, 'Hello')
        self.assertTrue(parsed.escalation_needed)
        self.assertEqual(parsed.clarifying_questions, ['Which version?'])

    def test_claim_support_detects_unrelated_text(self):
        score, supported = evaluate_claim_support(
            'Hold the reset button for ten seconds',
            ['Hold the reset button for ten seconds.'],
        )
        self.assertTrue(supported)
        self.assertGreater(score, 0.4)
        score, supported = evaluate_claim_support(
            'Billing is always refunded automatically',
            ['Hold the reset button for ten seconds.'],
        )
        self.assertFalse(supported)

    def test_recovery_settles_abandoned_generating_drafts(self):
        case = self.create_case()
        draft = Draft.objects.create(
            case=case,
            version=1,
            draft_type=Draft.TYPE_CUSTOMER_REPLY,
            content='',
            status=Draft.STATUS_GENERATING,
            created_by=self.owner,
        )
        Draft.objects.filter(pk=draft.pk).update(
            updated_at=timezone.now() - timedelta(minutes=30)
        )
        updated_count = discover_interrupted_drafts(older_than_minutes=10)
        self.assertEqual(updated_count, 1)
        draft.refresh_from_db()
        self.assertEqual(draft.status, Draft.STATUS_FAILED)
        self.assertEqual(draft.error_code, 'generation_interrupted')
