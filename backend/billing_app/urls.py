from django.urls import path
from . import views

app_name = 'billing'

urlpatterns = [
    path('organizations/<uuid:org_id>/subscription/', views.SubscriptionDetailView.as_view(), name='subscription-detail'),
    path('organizations/<uuid:org_id>/usage/', views.UsageListView.as_view(), name='usage-list'),
]
