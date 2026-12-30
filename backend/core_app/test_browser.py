"""Browser regression tests for the Django-served React B2B application."""

import os
import secrets
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import tag
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from core_app.models import Organization, User


@tag('browser')
class SpaBrowserRegressionTests(StaticLiveServerTestCase):
    """Exercise the built SPA at Django's production ``/app/`` mount."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not (Path(settings.BASE_DIR) / 'static' / 'frontend' / 'index.html').exists():
            cls.skipTest(
                cls,
                'Built frontend missing; run `npm ci && npm run build` in frontend/.',
            )

    def setUp(self):
        self.password = secrets.token_urlsafe(24)
        self.user = User.objects.create_user(
            email='spa-router@example.test',
            password=self.password,
            first_name='Router',
            last_name='Tester',
        )
        self.user.is_active = True
        self.user.email_verified_at = timezone.now()
        self.user.save()
        self.organization = Organization.objects.create_organization(
            'SPA Regression Org', self.user
        )

    def test_app_mount_login_routes_and_static_assets(self):
        nested_path = f'/app/orgs/{self.organization.id}/knowledge'
        assets = []
        page_errors = []

        with sync_playwright() as driver:
            executable = os.environ.get('PRIVAI_BROWSER_EXECUTABLE')
            browser = driver.chromium.launch(
                **({'executable_path': executable} if executable else {})
            )
            page = browser.new_page()
            page.on('pageerror', lambda error: page_errors.append(str(error)))
            page.on(
                'response',
                lambda response: assets.append(response)
                if '/static/frontend/' in response.url
                else None,
            )

            # `/app` redirects to `/app/`; the unauthenticated SPA then sends
            # the browser to the login route inside the same mount.
            page.goto(self.live_server_url + '/app', wait_until='networkidle')
            expect(page).to_have_url(self.live_server_url + '/app/login')
            expect(
                page.get_by_role('heading', name='Sign in to your workspace')
            ).to_be_visible()

            asset_responses = {response.url: response.status for response in assets}
            self.assertTrue(
                any(
                    url.endswith('.js') and status == 200
                    for url, status in asset_responses.items()
                ),
                asset_responses,
            )
            self.assertTrue(
                any(
                    url.endswith('.css') and status == 200
                    for url, status in asset_responses.items()
                ),
                asset_responses,
            )

            # An unauthenticated deep link is preserved and restored after login.
            page.goto(self.live_server_url + nested_path, wait_until='networkidle')
            expect(page).to_have_url(self.live_server_url + '/app/login')
            page.get_by_label('Email').fill(self.user.email)
            page.get_by_label('Password').fill(self.password)
            page.get_by_role('button', name='Sign in').click()
            expect(page).to_have_url(self.live_server_url + nested_path)
            expect(
                page.get_by_role('heading', name='Knowledge', exact=True)
            ).to_be_visible()

            # Refreshing a nested client route must return the SPA shell and
            # keep the route and session intact.
            page.reload(wait_until='networkidle')
            expect(page).to_have_url(self.live_server_url + nested_path)
            expect(
                page.get_by_role('heading', name='Knowledge', exact=True)
            ).to_be_visible()

            # Unknown client routes are rendered by the SPA 404 view rather
            # than a Django 404.
            unknown_path = '/app/not-a-real-route'
            page.goto(self.live_server_url + unknown_path, wait_until='networkidle')
            expect(page).to_have_url(self.live_server_url + unknown_path)
            expect(page.get_by_text('Page not found')).to_be_visible()

            page.get_by_role('button', name='Sign out').click()
            expect(page).to_have_url(self.live_server_url + '/app/login')

            # The session is gone and protected routes bounce back to login.
            page.goto(self.live_server_url + nested_path, wait_until='networkidle')
            expect(page).to_have_url(self.live_server_url + '/app/login')
            self.assertEqual(
                page.request.get(self.live_server_url + '/api/v2/auth/me/').status,
                401,
            )
            self.assertEqual(page_errors, [])
            browser.close()
