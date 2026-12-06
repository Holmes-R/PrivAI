from django.shortcuts import get_object_or_404
from rest_framework import generics, permissions
from core_app.models import Organization, Membership
from core_app.permissions import MinRolePermission
from .models import Subscription, UsageRecord
from .serializers import SubscriptionSerializer, UsageRecordSerializer

class BillingAdminPermission(MinRolePermission):
    min_role = Membership.ROLE_ADMINISTRATOR

class BillingBaseView:
    def get_organization(self):
        return get_object_or_404(Organization, pk=self.kwargs['org_id'])

class SubscriptionDetailView(BillingBaseView, generics.RetrieveAPIView):
    serializer_class = SubscriptionSerializer
    permission_classes = [permissions.IsAuthenticated, BillingAdminPermission]

    def get_object(self):
        return get_object_or_404(
            Subscription, 
            organization_id=self.kwargs['org_id']
        )

class UsageListView(BillingBaseView, generics.ListAPIView):
    serializer_class = UsageRecordSerializer
    permission_classes = [permissions.IsAuthenticated, BillingAdminPermission]
    
    def get_queryset(self):
        return UsageRecord.objects.filter(
            organization_id=self.kwargs['org_id']
        ).order_by('-record_date')
