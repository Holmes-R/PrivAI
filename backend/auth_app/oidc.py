"""Session-bound authorization code flow for one operator-configured issuer."""

import secrets
from uuid import UUID

from authlib.integrations.django_client import OAuth
from django.conf import settings
from django.contrib.auth import login
from django.core.validators import validate_email
from django.db import transaction
from django.http import HttpResponseBadRequest, HttpResponseForbidden, Http404
from django.shortcuts import redirect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from .models import OIDCIdentity, UserProfile
from .workspaces import personal_workspace


def provider():
    if not (
        settings.OIDC_ISSUER.startswith("https://")
        and settings.OIDC_CLIENT_ID
        and settings.OIDC_CLIENT_SECRET
        and settings.OIDC_REDIRECT_URI.startswith("https://")
    ):
        raise Http404
    client = OAuth().register(
        "company",
        client_id=settings.OIDC_CLIENT_ID,
        client_secret=settings.OIDC_CLIENT_SECRET,
        server_metadata_url=settings.OIDC_ISSUER.rstrip("/")
        + "/.well-known/openid-configuration",
        client_kwargs={
            "scope": "openid email",
            "code_challenge_method": "S256",
            "default_timeout": 10,
        },
    )

    return client


def valid_metadata(client):
    metadata = client.load_server_metadata()
    return metadata.get("issuer") == settings.OIDC_ISSUER and all(
        str(metadata.get(key, "")).startswith("https://")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri")
    )


@require_POST
@sensitive_post_parameters("password")
def start(request):
    client = provider()
    user_id = None
    if request.user.is_authenticated:
        if not request.user.check_password(request.POST.get("password", "")):
            return HttpResponseForbidden(
                "Confirm your account password to link company sign-in."
            )
        user_id = request.user.pk
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    request.session["company_flow"] = [state, user_id, nonce]
    try:
        if valid_metadata(client):
            return client.authorize_redirect(
                request, settings.OIDC_REDIRECT_URI, state=state, nonce=nonce
            )
    except Exception:
        pass
    return HttpResponseBadRequest("Company sign-in is unavailable.")


@require_GET
@sensitive_variables()
def callback(request):
    client = provider()
    flow = request.session.pop("company_flow", None)
    if not flow or flow[:2] != [request.GET.get("state"), request.user.pk]:
        return HttpResponseForbidden("Start company sign-in again.")
    try:
        if not valid_metadata(client):
            raise ValueError
        token = client.authorize_access_token(
            request,
            claims_options={
                "iss": {"essential": True, "value": settings.OIDC_ISSUER},
                "aud": {"essential": True, "values": [settings.OIDC_CLIENT_ID]},
            },
        )
        claims = token["userinfo"]
        subject = claims["sub"]
        if not (
            token["id_token"]
            and claims["iss"] == settings.OIDC_ISSUER
            and claims.get("nonce") == flow[2]
            and isinstance(subject, str)
            and 0 < len(subject) <= 255
        ):
            raise ValueError
        with transaction.atomic():
            identity = (
                OIDCIdentity.objects.select_related("user")
                .filter(issuer=settings.OIDC_ISSUER, subject=subject)
                .first()
            )
            if identity:
                user = identity.user
                if flow[1] and user.pk != flow[1]:
                    raise ValueError
            else:
                email = claims["email"]
                validate_email(email)
                if claims.get("email_verified") is not True:
                    raise ValueError
                if flow[1]:
                    user = request.user
                    if user.email.casefold() != email.casefold():
                        raise ValueError
                elif UserProfile.objects.filter(email__iexact=email).exists():
                    return HttpResponseForbidden(
                        "Sign in with your password and link from Workspaces."
                    )
                else:
                    user = UserProfile.objects.create_user(email=email)
                identity = OIDCIdentity.objects.create(
                    issuer=settings.OIDC_ISSUER, subject=subject, user=user
                )
            tenant = settings.SHAREPOINT_TENANT_ID
            if tenant and claims["iss"] == f"https://login.microsoftonline.com/{tenant}/v2.0":
                oid = UUID(claims["oid"]) if claims.get("tid") == tenant and claims.get("oid") else None
                identity.entra_oid = oid
                identity.save(update_fields=["entra_oid"])
            if not user.is_active:
                raise ValueError
            personal_workspace(user)
    except Exception:
        return HttpResponseBadRequest("Company sign-in could not be verified.")
    login(request, user)
    return redirect("/documents/")
