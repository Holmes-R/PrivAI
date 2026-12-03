from django.urls import path
from . import oidc, team, views
from rest_framework_simplejwt.views import TokenRefreshView

urlpatterns = [
    path("workspaces/", team.teams, name="workspaces"),
    path("company/start/", oidc.start, name="company-start"),
    path("company/callback/", oidc.callback, name="company-callback"),
    path("session/login/", views.SessionLoginView.as_view(), name="session-login"),
    path("session/register/", views.SessionRegisterView.as_view(), name="session-register"),
    path("session/logout/", views.SessionLogoutView.as_view(), name="session-logout"),
    path("register/", views.RegisterView.as_view(), name="register"),
    path("login/", views.LoginView.as_view(), name="login"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("me/", views.UserProfileView.as_view(), name="me"),
]