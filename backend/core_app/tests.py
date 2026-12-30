"""Tests for authentication, organizations and tenant isolation."""

from datetime import timedelta

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from billing_app.models import PlanLimits, Subscription

from . import services
from .models import (
    EmailVerification,
    LoginAttempt,
    Membership,
    Organization,
    User,
)


def make_user(email, password='CorrectHorse9Battery', verified=True):
    user = User.objects.create_user(
        email=email, password=password, first_name='Test', last_name='User'
    )
    if verified:
        user.email_verified_at = timezone.now()
        user.is_active = True
        user.save(update_fields=['email_verified_at', 'is_active'])
    return user


def add_subscription(organization, *, seats=100, documents=1000, generations=1000):
    now = timezone.now()
    subscription = Subscription.objects.create(
        organization=organization,
        stripe_subscription_id=f'sub-{organization.id}',
        stripe_price_id='price-test',
        status=Subscription.STATUS_ACTIVE,
        current_period_start=now,
        current_period_end=now + timedelta(days=30),
    )
    PlanLimits.objects.create(
        subscription=subscription,
        max_agent_seats=seats,
        max_storage_bytes=100 * 1024 * 1024,
        max_documents=documents,
        monthly_generation_allowance=generations,
    )
    return subscription


class RegistrationTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_registration_creates_unverified_account(self):
        response = self.client.post(
            '/api/v2/auth/register/',
            {
                'email': 'New.Person@Example.com',
                'password': 'CorrectHorse9Battery',
                'first_name': 'New',
                'last_name': 'Person',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email='new.person@example.com')
        self.assertFalse(user.is_active)
        self.assertIsNone(user.email_verified_at)
        self.assertTrue(EmailVerification.objects.filter(user=user).exists())

    def test_duplicate_email_rejected(self):
        make_user('taken@example.com')
        response = self.client.post(
            '/api/v2/auth/register/',
            {
                'email': 'taken@example.com',
                'password': 'CorrectHorse9Battery',
                'first_name': 'A',
                'last_name': 'B',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error']['code'], 'validation_error')

    def test_weak_password_rejected(self):
        response = self.client.post(
            '/api/v2/auth/register/',
            {
                'email': 'weak@example.com',
                'password': 'short',
                'first_name': 'A',
                'last_name': 'B',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class EmailVerificationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user('verify@example.com', verified=False)
        services.issue_email_verification(self.user)
        self.token = EmailVerification.objects.get(user=self.user).token

    def test_login_blocked_before_verification(self):
        response = self.client.post(
            '/api/v2/auth/login/',
            {'email': 'verify@example.com', 'password': 'CorrectHorse9Battery'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['error']['code'], 'email_unverified')

    def test_verification_activates_account(self):
        response = self.client.post(
            '/api/v2/auth/verify-email/', {'token': self.token}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.assertIsNotNone(self.user.email_verified_at)

    def test_token_is_single_use(self):
        self.client.post(
            '/api/v2/auth/verify-email/', {'token': self.token}, format='json'
        )
        response = self.client.post(
            '/api/v2/auth/verify-email/', {'token': self.token}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error']['code'], 'invalid_token')

    def test_expired_token_rejected(self):
        EmailVerification.objects.filter(user=self.user).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        response = self.client.post(
            '/api/v2/auth/verify-email/', {'token': self.token}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error']['code'], 'token_expired')


class LoginTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user('agent@example.com')

    def test_login_success_returns_tokens(self):
        response = self.client.post(
            '/api/v2/auth/login/',
            {'email': 'agent@example.com', 'password': 'CorrectHorse9Battery'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)

    def test_wrong_password_rejected(self):
        response = self.client.post(
            '/api/v2/auth/login/',
            {'email': 'agent@example.com', 'password': 'WrongPassword123'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data['error']['code'], 'invalid_credentials')

    @override_settings(MAX_LOGIN_ATTEMPTS=3, LOGIN_ATTEMPT_WINDOW_MINUTES=15)
    def test_brute_force_lockout(self):
        for _ in range(3):
            self.client.post(
                '/api/v2/auth/login/',
                {'email': 'agent@example.com', 'password': 'WrongPassword123'},
                format='json',
            )
        response = self.client.post(
            '/api/v2/auth/login/',
            {'email': 'agent@example.com', 'password': 'CorrectHorse9Battery'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(response.data['error']['code'], 'rate_limited')
        self.assertEqual(
            LoginAttempt.objects.filter(successful=False).count(), 3
        )


class SessionLoginTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user('session@example.com')

    def test_csrf_endpoint_sets_cookie(self):
        response = self.client.get('/api/v2/auth/csrf/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('csrftoken', response.cookies)

    def test_session_login_requires_csrf_token(self):
        from rest_framework.test import APIClient

        client = APIClient(enforce_csrf_checks=True)
        response = client.post(
            '/api/v2/auth/session/login/',
            {
                'email': 'session@example.com',
                'password': 'CorrectHorse9Battery',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_session_login_succeeds_with_csrf_token(self):
        from rest_framework.test import APIClient

        client = APIClient(enforce_csrf_checks=True)
        client.get('/api/v2/auth/csrf/')
        token = client.cookies['csrftoken'].value
        response = client.post(
            '/api/v2/auth/session/login/',
            {
                'email': 'session@example.com',
                'password': 'CorrectHorse9Battery',
            },
            format='json',
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        me = client.get('/api/v2/auth/me/')
        self.assertEqual(me.status_code, status.HTTP_200_OK)
        self.assertEqual(me.data['user']['email'], 'session@example.com')


class PasswordResetTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user('reset@example.com')

    def test_reset_flow_changes_password(self):
        response = self.client.post(
            '/api/v2/auth/password-reset/',
            {'email': 'reset@example.com'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)

        from .models import PasswordResetToken

        token = PasswordResetToken.objects.get(user=self.user).token
        response = self.client.post(
            '/api/v2/auth/password-reset/confirm/',
            {'token': token, 'new_password': 'AnotherGood9Password'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('AnotherGood9Password'))

    def test_unknown_email_does_not_reveal_existence(self):
        response = self.client.post(
            '/api/v2/auth/password-reset/',
            {'email': 'nobody@example.com'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)


class OrganizationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.owner = make_user('owner@example.com')
        self.outsider = make_user('outsider@example.com')
        self.client.force_authenticate(self.owner)

    def test_create_organization_makes_owner(self):
        response = self.client.post(
            '/api/v2/organizations/', {'name': 'Acme Support'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        organization = Organization.objects.get(name='Acme Support')
        membership = Membership.objects.get(
            organization=organization, user=self.owner
        )
        self.assertEqual(membership.role, Membership.ROLE_OWNER)

    def test_non_member_cannot_read_organization(self):
        organization = services.create_organization('Private Org', self.owner)
        self.client.force_authenticate(self.outsider)
        response = self.client.get(f'/api/v2/organizations/{organization.id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_only_shows_member_organizations(self):
        services.create_organization('Mine', self.owner)
        services.create_organization('Theirs', self.outsider)
        response = self.client.get('/api/v2/organizations/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        names = [row['name'] for row in response.data['results']]
        self.assertEqual(names, ['Mine'])


class MembershipTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.owner = make_user('owner2@example.com')
        self.agent = make_user('agent2@example.com')
        self.organization = services.create_organization('Team', self.owner)
        Membership.objects.create(
            organization=self.organization,
            user=self.agent,
            role=Membership.ROLE_SUPPORT_AGENT,
        )
        add_subscription(self.organization)
        self.client.force_authenticate(self.owner)

    def test_agent_cannot_invite(self):
        self.client.force_authenticate(self.agent)
        response = self.client.post(
            f'/api/v2/organizations/{self.organization.id}/invitations/',
            {'email': 'new@example.com', 'role': 'support_agent'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['error']['code'], 'permission_denied')

    def test_owner_can_invite(self):
        response = self.client.post(
            f'/api/v2/organizations/{self.organization.id}/invitations/',
            {'email': 'new@example.com', 'role': 'support_agent'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_cannot_remove_last_owner(self):
        response = self.client.delete(
            f'/api/v2/organizations/{self.organization.id}/members/{self.owner.id}/'
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(
            Membership.objects.filter(
                organization=self.organization, user=self.owner
            ).exists()
        )


class InvitationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.owner = make_user('owner3@example.com')
        self.organization = services.create_organization('Invite Co', self.owner)
        add_subscription(self.organization)

    def test_invitation_requires_matching_email(self):
        invitation = services.invite_member(
            self.organization,
            'invited@example.com',
            Membership.ROLE_SUPPORT_AGENT,
            self.owner,
        )
        wrong_user = make_user('someone-else@example.com')
        self.client.force_authenticate(wrong_user)
        response = self.client.post(
            '/api/v2/invitations/accept/',
            {'token': invitation.token},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_invitation_accept_creates_membership(self):
        invitation = services.invite_member(
            self.organization,
            'invited@example.com',
            Membership.ROLE_KNOWLEDGE_MANAGER,
            self.owner,
        )
        invitee = make_user('invited@example.com')
        self.client.force_authenticate(invitee)
        response = self.client.post(
            '/api/v2/invitations/accept/',
            {'token': invitation.token},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        membership = Membership.objects.get(
            organization=self.organization, user=invitee
        )
        self.assertEqual(membership.role, Membership.ROLE_KNOWLEDGE_MANAGER)
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.accepted_at)


class HealthTests(APITestCase):
    def test_liveness(self):
        response = self.client.get('/health/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_readiness_checks_database_and_pgvector(self):
        from unittest.mock import MagicMock, patch

        cursor = MagicMock()
        database = MagicMock()
        database.cursor.return_value.__enter__.return_value = cursor

        with patch('privai_django.urls_b2b.connection', database):
            cursor.fetchone.return_value = (1,)
            response = self.client.get('/ready/')
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                response.json(),
                {'ready': True, 'database': True, 'pgvector': True},
            )

            cursor.fetchone.return_value = None
            response = self.client.get('/ready/')
            self.assertEqual(response.status_code, 503)
            self.assertFalse(response.json()['pgvector'])

        database.cursor.side_effect = RuntimeError('database offline')
        with patch('privai_django.urls_b2b.connection', database):
            response = self.client.get('/ready/')
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json()['database'])


class DeploymentCommandTests(APITestCase):
    def test_ensure_b2b_database_is_noop_on_sqlite(self):
        from io import StringIO

        from django.core.management import call_command

        output = StringIO()
        call_command('ensure_b2b_database', stdout=output)
        self.assertIn('not PostgreSQL', output.getvalue())


class SpaServingTests(APITestCase):
    def test_missing_build_returns_503(self):
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as empty:
            with patch('core_app.spa.finders.find', return_value=None):
                with override_settings(STATIC_ROOT=empty):
                    response = self.client.get('/app/')
        self.assertEqual(response.status_code, 503)

    def test_serves_built_index_for_client_routes(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / 'index.html'
            index.write_text('<html><body>PrivAI</body></html>')
            with patch(
                'core_app.spa.finders.find', return_value=str(index)
            ):
                response = self.client.get('/app/orgs/123/knowledge')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'text/html')
        body = b''.join(response.streaming_content)
        self.assertIn(b'PrivAI', body)
        self.assertEqual(response.headers['Cache-Control'], 'no-cache')

    def test_root_redirects_to_the_app(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], '/app/')


class InventoryHelperTests(APITestCase):
    def test_sha256_file_matches_hashlib(self):
        import hashlib
        import tempfile
        from pathlib import Path

        from .management.commands.inventory_legacy import sha256_file

        payload = b'privai-inventory-check'
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'original.pdf'
            path.write_bytes(payload)
            self.assertEqual(
                sha256_file(path), hashlib.sha256(payload).hexdigest()
            )

    def test_resolve_media_path_rejects_traversal(self):
        import tempfile

        from .management.commands.inventory_legacy import resolve_media_path

        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(resolve_media_path(root, '../outside.txt'))

    def test_resolve_media_path_accepts_relative_file(self):
        import tempfile
        from pathlib import Path

        from .management.commands.inventory_legacy import resolve_media_path

        with tempfile.TemporaryDirectory() as root:
            resolved = resolve_media_path(root, 'documents/2025/01/a.pdf')
            self.assertIsNotNone(resolved)
            self.assertTrue(str(resolved).startswith(str(Path(root).resolve())))

    def test_resolve_media_path_rejects_escaping_symlink(self):
        import os
        import tempfile
        from pathlib import Path

        from .management.commands.inventory_legacy import resolve_media_path

        with tempfile.TemporaryDirectory() as root:
            with tempfile.TemporaryDirectory() as outside:
                secret = Path(outside) / 'secret.pdf'
                secret.write_bytes(b'private')
                link = Path(root) / 'link.pdf'
                try:
                    os.symlink(secret, link)
                except (OSError, NotImplementedError):
                    self.skipTest('symlinks unavailable on this platform')
                self.assertIsNone(resolve_media_path(root, 'link.pdf'))


class InventoryCommandTests(APITestCase):
    def test_missing_legacy_tables_fail_safely(self):
        """Without legacy tables the command writes a report, then errors."""
        import json
        import tempfile
        from pathlib import Path

        from django.core.management import call_command
        from django.core.management.base import CommandError

        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / 'inventory.json'
            with self.assertRaises(CommandError):
                call_command('inventory_legacy', json_path=str(report_path))

            self.assertTrue(report_path.exists())
            report = json.loads(report_path.read_text(encoding='utf-8'))
            self.assertIn('users', report['tables']['missing'])
            self.assertTrue(
                any(
                    error.startswith('required_table_missing')
                    for error in report['errors']
                )
            )
