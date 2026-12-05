from rest_framework import serializers
from .models import Subscription, UsageRecord, PlanLimits

class PlanLimitsSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlanLimits
        fields = '__all__'

class SubscriptionSerializer(serializers.ModelSerializer):
    limits = PlanLimitsSerializer(read_only=True)
    class Meta:
        model = Subscription
        fields = ['id', 'status', 'current_period_end', 'limits']

class UsageRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = UsageRecord
        fields = '__all__'
