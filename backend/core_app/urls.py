"""URL routes for authentication, organizations and membership."""

from django.urls import path

from . import views

app_name = 'core'

urlpatterns = [
    # Authentication
    path('auth/register/', views.RegisterView.as_view(), name='register'),
    path('auth/verify-email/', views.VerifyEmailView.as_view(), name='verify-email'),
    path(
        'auth/resend-verification/',
        views.ResendVerificationView.as_view(),
        name='resend-verification',
    ),
    path('auth/login/', views.LoginView.as_view(), name='login'),
    path(
        'auth/session/login/',
        views.SessionLoginView.as_view(),
        name='session-login',
    ),
    path('auth/logout/', views.LogoutView.as_view(), name='logout'),
    path('auth/csrf/', views.CsrfTokenView.as_view(), name='csrf'),
    path(
        'auth/session/logout/',
        views.SessionLogoutView.as_view(),
        name='session-logout',
    ),
    path(
        'auth/password-reset/',
        views.PasswordResetRequestView.as_view(),
        name='password-reset',
    ),
    path(
        'auth/password-reset/confirm/',
        views.PasswordResetConfirmView.as_view(),
        name='password-reset-confirm',
    ),
    path('auth/me/', views.MeView.as_view(), name='me'),
    # Organizations
    path(
        'organizations/',
        views.OrganizationListCreateView.as_view(),
        name='organization-list',
    ),
    path(
        'organizations/<uuid:org_id>/',
        views.OrganizationDetailView.as_view(),
        name='organization-detail',
    ),
    path(
        'organizations/<uuid:org_id>/members/',
        views.OrganizationMemberListView.as_view(),
        name='organization-members',
    ),
    path(
        'organizations/<uuid:org_id>/members/<uuid:user_id>/',
        views.OrganizationMemberDetailView.as_view(),
        name='organization-member-detail',
    ),
    path(
        'organizations/<uuid:org_id>/invitations/',
        views.OrganizationInvitationListCreateView.as_view(),
        name='organization-invitations',
    ),
    path(
        'invitations/accept/',
        views.InvitationAcceptView.as_view(),
        name='invitation-accept',
    ),
]
