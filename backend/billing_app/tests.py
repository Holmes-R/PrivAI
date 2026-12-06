from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from core_app.models import User, Organization, Membership
from billing_app.models import Subscription, UsageRecord
from django.utils import timezone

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
