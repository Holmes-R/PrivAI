from django.shortcuts import get_object_or_404
from rest_framework import generics, status, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from core_app.permissions import require_role
from .models import Subscription, UsageRecord
from .serializers import SubscriptionSerializer, UsageRecordSerializer

class SubscriptionDetailView(generics.RetrieveAPIView):
    serializer_class = SubscriptionSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return get_object_or_404(Subscription, organization_id=self.kwargs['org_id'])

class UsageListView(generics.ListAPIView):
    serializer_class = UsageRecordSerializer
    
    def get_queryset(self):
        return UsageRecord.objects.filter(organization_id=self.kwargs['org_id']).order_by('-record_date')
