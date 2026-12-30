import threading
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from billing_app import services as quota
from billing_app.models import (
    PlanLimits,
    QuotaReservation,
    Subscription,
    UsageRecord,
)
from core_app import services as core_services
from core_app.models import (
    Membership,
    Organization,
    OrganizationInvitation,
    User,
)
from knowledge_app.models import (
    CustomerAccount,
    DocumentRevision,
    KnowledgeDocument,
)
from knowledge_app.tests import KnowledgeApiTestCase
from support_app.generation import discover_interrupted_drafts
from support_app.models import Draft, SupportCase


class BillingAuthorizationTests(APITestCase):
    def setUp(self):
        self.org1 = Organization.objects.create_organization('Org 1', User.objects.create_user(email='o1@a.com', password='x'))
        self.org2 = Organization.objects.create_organization('Org 2', User.objects.create_user(email='o2@a.com', password='x'))
        
        self.admin = User.objects.create_user(email='admin@a.com', password='x')
        Membership.objects.create(organization=self.org1, user=self.admin, role=Membership.ROLE_ADMINISTRATOR)
        
        self.agent = User.objects.create_user(email='agent@a.com', password='x')
        Membership.objects.create(organization=self.org1, user=self.agent, role=Membership.ROLE_SUPPORT_AGENT)
        
        self.sub1 = Subscription.objects.create(
            organization=self.org1,
            stripe_subscription_id='sub_1',
            stripe_price_id='price_1',
            status=Subscription.STATUS_ACTIVE,
            current_period_start=timezone.now(),
            current_period_end=timezone.now() + timezone.timedelta(days=30)
        )
        self.usage1 = UsageRecord.objects.create(
            organization=self.org1,
            record_date=timezone.now().date(),
            metric=UsageRecord.METRIC_GENERATIONS,
            value=10
        )

    def test_admin_access_own_org(self):
        self.client.force_authenticate(user=self.admin)
        url = reverse('billing:subscription-detail', kwargs={'org_id': self.org1.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_agent_access_denied(self):
        self.client.force_authenticate(user=self.agent)
        url = reverse('billing:subscription-detail', kwargs={'org_id': self.org1.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_access_unrelated_org(self):
        self.client.force_authenticate(user=self.admin)
        url = reverse('billing:subscription-detail', kwargs={'org_id': self.org2.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_no_membership_access_denied(self):
        user = User.objects.create_user(email='stranger@a.com', password='x')
        self.client.force_authenticate(user=user)
        url = reverse('billing:subscription-detail', kwargs={'org_id': self.org1.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


def make_org(name='Quota Org'):
    owner = User.objects.create_user(
        email=f'owner-{uuid.uuid4().hex[:8]}@example.test',
        password='CorrectHorse9Battery',
    )
    return Organization.objects.create_organization(name, owner), owner


def add_limits(
    organization,
    *,
    status=Subscription.STATUS_ACTIVE,
    max_documents=10,
    max_storage_bytes=10000,
    monthly_generation_allowance=10,
    max_agent_seats=10,
    current_period_start=None,
    current_period_end=None,
    trial_end=None,
    with_limits=True,
):
    now = timezone.now()
    subscription = Subscription.objects.create(
        organization=organization,
        stripe_subscription_id=f'sub-{uuid.uuid4().hex}',
        stripe_price_id='price-test',
        status=status,
        current_period_start=current_period_start or now - timedelta(days=1),
        current_period_end=current_period_end or now + timedelta(days=30),
        trial_end=trial_end,
    )
    if with_limits:
        PlanLimits.objects.create(
            subscription=subscription,
            max_agent_seats=max_agent_seats,
            max_storage_bytes=max_storage_bytes,
            max_documents=max_documents,
            monthly_generation_allowance=monthly_generation_allowance,
        )
    return subscription


class QuotaServiceTests(TestCase):
    def setUp(self):
        self.organization, self.owner = make_org()
        self.subscription = add_limits(
            self.organization,
            max_documents=2,
            max_storage_bytes=100,
            monthly_generation_allowance=1,
            max_agent_seats=2,
        )

    def test_reserve_checks_usage_reservations_and_releases_capacity(self):
        first = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
            reference_type='test', reference_id=uuid.uuid4(),
        )
        second = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
            reference_type='test', reference_id=uuid.uuid4(),
        )
        with self.assertRaises(quota.QuotaExceeded) as context:
            quota.reserve_quota(
                self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
                reference_type='test', reference_id=uuid.uuid4(),
            )
        self.assertEqual(context.exception.code, 'quota_exceeded')
        self.assertEqual(context.exception.status_code, 402)

        quota.release_quota(first.pk)
        third = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
            reference_type='test', reference_id=uuid.uuid4(),
        )
        self.assertEqual(third.status, QuotaReservation.STATUS_RESERVED)
        self.assertNotEqual(second.pk, third.pk)

    def test_retry_reserve_is_idempotent_and_conflicts_on_different_amount(self):
        reference = uuid.uuid4()
        first = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_STORAGE, 10,
            reference_type='doc', reference_id=reference,
        )
        retry = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_STORAGE, 10,
            reference_type='doc', reference_id=reference,
        )
        self.assertEqual(retry.pk, first.pk)
        with self.assertRaises(quota.QuotaError) as context:
            quota.reserve_quota(
                self.organization, QuotaReservation.RESOURCE_STORAGE, 11,
                reference_type='doc', reference_id=reference,
            )
        self.assertEqual(context.exception.code, 'reservation_conflict')
        self.assertEqual(context.exception.status_code, 409)

    def test_settle_and_release_are_retry_safe(self):
        reference = uuid.uuid4()
        reserved = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_STORAGE, 20,
            reference_type='doc', reference_id=reference,
        )
        settled = quota.settle_quota(reserved.pk, 12)
        self.assertEqual(settled.status, QuotaReservation.STATUS_SETTLED)
        self.assertEqual(settled.amount_used, 12)
        usage = UsageRecord.objects.get(
            organization=self.organization,
            metric=UsageRecord.METRIC_STORAGE_BYTES,
        )
        self.assertEqual(usage.value, 12)

        again = quota.settle_quota(reserved.pk, 12)
        self.assertEqual(again.pk, settled.pk)
        usage.refresh_from_db()
        self.assertEqual(usage.value, 12)

        released = quota.release_quota(reserved.pk)
        self.assertEqual(released.status, QuotaReservation.STATUS_SETTLED)
        self.assertEqual(released.amount_used, 12)

        second = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_STORAGE, 10,
            reference_type='doc', reference_id=uuid.uuid4(),
        )
        quota.release_quota(second.pk)
        quota.release_quota(second.pk)
        self.assertEqual(
            quota.release_quota(second.pk).status,
            QuotaReservation.STATUS_RELEASED,
        )
        with self.assertRaises(quota.QuotaError) as context:
            quota.settle_quota(second.pk, 1)
        self.assertEqual(context.exception.code, 'reservation_released')

    def test_settle_cannot_exceed_reserved_amount(self):
        reserved = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_STORAGE, 10,
            reference_type='doc', reference_id=uuid.uuid4(),
        )
        with self.assertRaises(quota.QuotaError) as context:
            quota.settle_quota(reserved.pk, 11)
        self.assertEqual(context.exception.code, 'validation_error')
        reserved.refresh_from_db()
        self.assertEqual(reserved.status, QuotaReservation.STATUS_RESERVED)

    def test_subscription_states(self):
        now = timezone.now()
        cases = [
            ('active', {}, True, None),
            (
                'trial_future',
                {'status': Subscription.STATUS_TRIAL,
                 'trial_end': now + timedelta(days=2)},
                True,
                None,
            ),
            (
                'trial_expired',
                {'status': Subscription.STATUS_TRIAL,
                 'trial_end': now - timedelta(seconds=1)},
                False,
                'trial_expired',
            ),
            (
                'trial_period_expired',
                {'status': Subscription.STATUS_TRIAL,
                 'trial_end': None,
                 'current_period_end': now - timedelta(seconds=1)},
                False,
                'trial_expired',
            ),
            (
                'past_due',
                {'status': Subscription.STATUS_PAST_DUE},
                False,
                'subscription_past_due',
            ),
            (
                'canceled',
                {'status': Subscription.STATUS_CANCELED},
                False,
                'subscription_inactive',
            ),
            (
                'incomplete',
                {'status': Subscription.STATUS_INCOMPLETE},
                False,
                'subscription_inactive',
            ),
        ]
        self.subscription.delete()
        for index, (label, overrides, allowed, code) in enumerate(cases):
            with self.subTest(label):
                Subscription.objects.filter(
                    organization=self.organization
                ).delete()
                overrides = dict(overrides)
                if (
                    overrides.get('status') == Subscription.STATUS_TRIAL
                    and 'current_period_end' not in overrides
                ):
                    overrides['current_period_end'] = now + timedelta(days=30)
                add_limits(self.organization, **overrides)
                if allowed:
                    reservation = quota.reserve_quota(
                        self.organization,
                        QuotaReservation.RESOURCE_GENERATION,
                        1,
                        reference_type='state',
                        reference_id=uuid.uuid4(),
                    )
                    quota.release_quota(reservation.pk)
                else:
                    with self.assertRaises(quota.QuotaError) as context:
                        quota.reserve_quota(
                            self.organization,
                            QuotaReservation.RESOURCE_GENERATION,
                            1,
                            reference_type='state',
                            reference_id=uuid.uuid4(),
                        )
                    self.assertEqual(context.exception.code, code)

    def test_missing_subscription_and_limits_are_denied(self):
        self.subscription.delete()
        with self.assertRaises(quota.QuotaError) as context:
            quota.reserve_quota(
                self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1
            )
        self.assertEqual(context.exception.code, 'subscription_missing')

        add_limits(self.organization, with_limits=False)
        with self.assertRaises(quota.QuotaError) as context:
            quota.reserve_quota(
                self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1
            )
        self.assertEqual(context.exception.code, 'plan_limits_missing')

    def test_expired_reservation_recovery_is_retry_safe(self):
        stale = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
            reference_type='stale', reference_id=uuid.uuid4(),
        )
        fresh = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
            reference_type='fresh', reference_id=uuid.uuid4(),
        )
        QuotaReservation.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(minutes=31)
        )
        released = quota.recover_expired_reservations()
        self.assertEqual(released, 1)
        self.assertEqual(
            quota.recover_expired_reservations(), 0
        )
        stale.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual(stale.status, QuotaReservation.STATUS_RELEASED)
        self.assertEqual(fresh.status, QuotaReservation.STATUS_RESERVED)

        stale_again = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
            reference_type='stale', reference_id=stale.reference_id,
        )
        self.assertNotEqual(stale_again.pk, stale.pk)
        self.assertEqual(stale_again.status, QuotaReservation.STATUS_RESERVED)

    def test_recover_quotas_command(self):
        stale = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
        )
        QuotaReservation.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(minutes=31)
        )
        call_command('recover_quotas')
        stale.refresh_from_db()
        self.assertEqual(stale.status, QuotaReservation.STATUS_RELEASED)

    def test_recover_b2b_command_runs_quota_recovery(self):
        stale = quota.reserve_quota(
            self.organization, QuotaReservation.RESOURCE_DOCUMENT, 1,
        )
        QuotaReservation.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(minutes=31)
        )
        call_command('recover_b2b')
        stale.refresh_from_db()
        self.assertEqual(stale.status, QuotaReservation.STATUS_RELEASED)


class QuotaWorkflowTests(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.limits = PlanLimits.objects.get(subscription=self.subscription)

    def upload(self, name='guide.txt', content=b'Press reset.'):
        return self.client.post(
            self.url('knowledge/upload/'),
            {
                'file': SimpleUploadedFile(name, content),
                'title': 'Uploaded guide',
            },
            format='multipart',
        )

    def test_article_creation_enforces_document_and_storage_limits(self):
        self.limits.max_documents = 1
        self.limits.save(update_fields=['max_documents'])
        document = self.create_article(content='Reset the widget.')
        self.assertTrue(
            QuotaReservation.objects.filter(
                reference_id=document.id,
                resource_type=QuotaReservation.RESOURCE_DOCUMENT,
                status=QuotaReservation.STATUS_SETTLED,
            ).exists()
        )
        response = self.client.post(
            self.url('knowledge/'),
            {
                'title': 'Second article',
                'file_type': KnowledgeDocument.FILE_TYPE_ARTICLE,
                'content': 'Another article.',
            },
            format='json',
        )
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.data['error']['code'], 'quota_exceeded')
        self.assertEqual(KnowledgeDocument.objects.count(), 1)
        self.assertFalse(
            QuotaReservation.objects.filter(
                status=QuotaReservation.STATUS_RESERVED
            ).exists()
        )

    def test_storage_quota_failure_does_not_create_article(self):
        self.limits.max_storage_bytes = 5
        self.limits.save(update_fields=['max_storage_bytes'])
        response = self.client.post(
            self.url('knowledge/'),
            {
                'title': 'Too large',
                'file_type': KnowledgeDocument.FILE_TYPE_ARTICLE,
                'content': 'This is longer than five bytes.',
            },
            format='json',
        )
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.data['error']['code'], 'quota_exceeded')
        self.assertEqual(KnowledgeDocument.objects.count(), 0)
        self.assertFalse(
            QuotaReservation.objects.filter(
                status=QuotaReservation.STATUS_RESERVED
            ).exists()
        )

    def test_upload_quota_is_enforced(self):
        self.limits.max_documents = 1
        self.limits.save(update_fields=['max_documents'])
        with override_settings(
            EMBEDDING_PROVIDER='hashing',
            INGESTION_SUBPROCESS=False,
        ):
            first = self.upload(content=b'First upload')
            second = self.upload(content=b'Second upload')
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 402)
        self.assertEqual(second.data['error']['code'], 'quota_exceeded')
        self.assertEqual(KnowledgeDocument.objects.count(), 1)
        self.assertFalse(
            QuotaReservation.objects.filter(
                status=QuotaReservation.STATUS_RESERVED
            ).exists()
        )

    def test_aborted_upload_releases_reserved_capacity_and_cleans_file(self):
        import tempfile

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(
                MEDIA_ROOT=media_root,
                EMBEDDING_PROVIDER='hashing',
                INGESTION_SUBPROCESS=False,
                DOCUMENT_MAX_BYTES=1024 * 1024,
            ):
                from knowledge_app.ingestion import uploads

                with patch(
                    'knowledge_app.ingestion.uploads.job_queue.enqueue',
                    side_effect=RuntimeError('queue offline'),
                ):
                    with self.assertRaises(RuntimeError):
                        uploads.create_uploaded_document(
                            self.organization,
                            self.owner,
                            SimpleUploadedFile('guide.txt', b'Retry me'),
                        )
                self.assertEqual(KnowledgeDocument.objects.count(), 0)
                self.assertFalse(
                    QuotaReservation.objects.filter(
                        status=QuotaReservation.STATUS_RESERVED
                    ).exists()
                )
                self.assertEqual(
                    QuotaReservation.objects.filter(
                        status=QuotaReservation.STATUS_RELEASED
                    ).count(),
                    2,
                )
                document, revision = uploads.create_uploaded_document(
                    self.organization,
                    self.owner,
                    SimpleUploadedFile('guide.txt', b'Retry me'),
                )
                self.assertEqual(revision.status, DocumentRevision.STATUS_PENDING)
                self.assertEqual(KnowledgeDocument.objects.count(), 1)

    def test_article_update_storage_quota_failure_does_not_add_revision(self):
        document = self.create_article(content='one')
        self.limits.max_storage_bytes = len(b'one') + 1
        self.limits.save(update_fields=['max_storage_bytes'])
        response = self.client.patch(
            self.url(f'knowledge/{document.id}/'),
            {'content': 'this update would exceed the limit'},
            format='json',
        )
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.data['error']['code'], 'quota_exceeded')
        document.refresh_from_db()
        self.assertEqual(document.revision, 1)
        self.assertFalse(
            QuotaReservation.objects.filter(
                status=QuotaReservation.STATUS_RESERVED
            ).exists()
        )

    def test_archive_and_purge_release_document_and_storage_usage(self):
        document = self.create_article(content='one')
        doc_usage = UsageRecord.objects.get(
            organization=self.organization,
            metric=UsageRecord.METRIC_DOCUMENTS,
        )
        storage_usage = UsageRecord.objects.get(
            organization=self.organization,
            metric=UsageRecord.METRIC_STORAGE_BYTES,
        )
        self.assertEqual(doc_usage.value, 1)
        self.assertEqual(storage_usage.value, 3)
        self.client.post(
            self.url(f'knowledge/{document.id}/archive/'), format='json'
        )
        doc_usage.refresh_from_db()
        self.assertEqual(doc_usage.value, 0)
        response = self.client.delete(
            self.url(f'knowledge/{document.id}/purge/')
        )
        self.assertEqual(response.status_code, 204)
        self.assertFalse(KnowledgeDocument.objects.filter(pk=document.pk).exists())
        doc_usage.refresh_from_db()
        storage_usage.refresh_from_db()
        self.assertEqual(doc_usage.value, 0)
        self.assertEqual(storage_usage.value, 0)


@override_settings(
    GENERATION_PROVIDER='deterministic',
    EMBEDDING_PROVIDER='hashing',
    RETRIEVAL_VECTOR_ENABLED=True,
    RETRIEVAL_CANDIDATES=20,
    RETRIEVAL_FINAL_LIMIT=5,
    RETRIEVAL_VECTOR_CANDIDATES=500,
)
class QuotaGenerationAndSeatWorkflowTests(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.limits = PlanLimits.objects.get(subscription=self.subscription)
        self.customer = CustomerAccount.objects.create(
            organization=self.organization, name='Customer'
        )
        self.case = SupportCase.objects.create(
            organization=self.organization,
            customer_account=self.customer,
            title='Help',
            agent=self.owner,
        )

    def test_generation_quota_is_enforced_and_failure_releases_capacity(self):
        self.limits.monthly_generation_allowance = 1
        self.limits.save(update_fields=['monthly_generation_allowance'])
        with override_settings(
            GENERATION_PROVIDER='openai', OPENAI_API_KEY=''
        ):
            failed = self.client.post(
                self.url(f'cases/{self.case.id}/drafts/'),
                {'draft_type': 'customer_reply'},
                format='json',
            )
        self.assertEqual(failed.status_code, 201)
        self.assertEqual(failed.data['status'], Draft.STATUS_FAILED)
        self.assertFalse(
            QuotaReservation.objects.filter(
                resource_type=QuotaReservation.RESOURCE_GENERATION,
                status=QuotaReservation.STATUS_RESERVED,
            ).exists()
        )
        first = self.client.post(
            self.url(f'cases/{self.case.id}/drafts/'),
            {'draft_type': 'customer_reply'},
            format='json',
        )
        self.assertEqual(first.status_code, 201)
        usage = UsageRecord.objects.get(
            organization=self.organization,
            metric=UsageRecord.METRIC_GENERATIONS,
        )
        self.assertEqual(usage.value, 1)
        second = self.client.post(
            self.url(f'cases/{self.case.id}/drafts/'),
            {'draft_type': 'internal_notes'},
            format='json',
        )
        self.assertEqual(second.status_code, 402)
        self.assertEqual(second.data['error']['code'], 'quota_exceeded')

    def test_interrupted_generation_releases_reservation(self):
        draft = Draft.objects.create(
            case=self.case,
            version=1,
            draft_type=Draft.TYPE_CUSTOMER_REPLY,
            content='',
            status=Draft.STATUS_GENERATING,
            created_by=self.owner,
        )
        reservation = quota.reserve_quota(
            self.organization,
            QuotaReservation.RESOURCE_GENERATION,
            1,
            reference_type='draft',
            reference_id=draft.id,
        )
        Draft.objects.filter(pk=draft.pk).update(
            updated_at=timezone.now() - timedelta(minutes=30)
        )
        self.assertEqual(
            discover_interrupted_drafts(older_than_minutes=10), 1
        )
        reservation.refresh_from_db()
        self.assertEqual(reservation.status, QuotaReservation.STATUS_RELEASED)

    def test_seat_quota_invite_accept_and_remove(self):
        self.limits.max_agent_seats = 4
        self.limits.save(update_fields=['max_agent_seats'])
        invitation = core_services.invite_member(
            self.organization,
            'seat@example.test',
            Membership.ROLE_SUPPORT_AGENT,
            self.owner,
        )
        with self.assertRaises(quota.QuotaExceeded):
            core_services.invite_member(
                self.organization,
                'extra@example.test',
                Membership.ROLE_SUPPORT_AGENT,
                self.owner,
            )
        invitee = User.objects.create_user(
            email='seat@example.test',
            password='CorrectHorse9Battery',
            first_name='Seat',
            last_name='User',
        )
        core_services.accept_invitation(invitee, invitation.token)
        usage = UsageRecord.objects.get(
            organization=self.organization,
            metric=UsageRecord.METRIC_ACTIVE_AGENTS,
        )
        self.assertEqual(usage.value, 4)
        with self.assertRaises(quota.QuotaExceeded):
            core_services.invite_member(
                self.organization,
                'extra@example.test',
                Membership.ROLE_SUPPORT_AGENT,
                self.owner,
            )
        core_services.remove_member(self.organization, invitee)
        usage.refresh_from_db()
        self.assertEqual(usage.value, 3)
        second = core_services.invite_member(
            self.organization,
            'extra@example.test',
            Membership.ROLE_SUPPORT_AGENT,
            self.owner,
        )
        self.assertIsNotNone(second.pk)


class QuotaConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.organization, self.owner = make_org('Concurrency Org')

    def tearDown(self):
        connections.close_all()

    def _run_concurrent(self, callables):
        barrier = threading.Barrier(len(callables))
        results = [None] * len(callables)

        def runner(index, callable_):
            try:
                barrier.wait(timeout=10)
                results[index] = ('ok', callable_())
            except Exception as exc:  # pragma: no cover - inspected by test
                results[index] = ('error', exc)
            finally:
                connections.close_all()

        threads = [
            threading.Thread(target=runner, args=(index, callable_))
            for index, callable_ in enumerate(callables)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        return results

    def test_concurrent_reservations_only_allow_final_slot(self):
        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL row locking is required')
        add_limits(
            self.organization,
            max_documents=1,
            monthly_generation_allowance=1,
            max_agent_seats=2,
        )

        def reserve():
            return quota.reserve_quota(
                self.organization,
                QuotaReservation.RESOURCE_DOCUMENT,
                1,
                reference_type='concurrent',
                reference_id=uuid.uuid4(),
            )

        results = self._run_concurrent([reserve, reserve])
        successes = [value for kind, value in results if kind == 'ok']
        errors = [value for kind, value in results if kind == 'error']
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], quota.QuotaExceeded)
        self.assertEqual(
            QuotaReservation.objects.filter(
                organization=self.organization,
                resource_type=QuotaReservation.RESOURCE_DOCUMENT,
                status=QuotaReservation.STATUS_RESERVED,
            ).count(),
            1,
        )

    def test_concurrent_invitation_acceptance_allows_one_final_seat(self):
        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL row locking is required')
        add_limits(self.organization, max_agent_seats=2, max_documents=10)
        now = timezone.now()
        invitations = []
        users = []
        for index in range(2):
            user = User.objects.create_user(
                email=f'concurrent-{index}@example.test',
                password='CorrectHorse9Battery',
                first_name='Concurrent',
                last_name='User',
            )
            users.append(user)
            invitations.append(
                OrganizationInvitation.objects.create(
                    organization=self.organization,
                    email=user.email,
                    role=Membership.ROLE_SUPPORT_AGENT,
                    token=f'token-{uuid.uuid4().hex}',
                    invited_by=self.owner,
                    expires_at=now + timedelta(days=1),
                )
            )

        results = self._run_concurrent(
            [
                (lambda user=user, invitation=invitation: core_services.accept_invitation(user, invitation.token))
                for user, invitation in zip(users, invitations)
            ]
        )
        successes = [value for kind, value in results if kind == 'ok']
        errors = [value for kind, value in results if kind == 'error']
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], quota.QuotaExceeded)
        self.assertEqual(
            Membership.objects.filter(organization=self.organization).count(),
            2,
        )
