"""API views for authentication, organizations and memberships."""

from django.contrib.auth import login as session_login, logout as session_logout
from django.contrib.auth.hashers import check_password, make_password
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from . import services
from .errors import ApiError, EMAIL_UNVERIFIED, INVALID_CREDENTIALS, RATE_LIMITED
from .models import Membership, Organization, User
from .permissions import require_role
from .tenancy import organization_for_member
from .serializers import (
    InvitationAcceptSerializer,
    InvitationCreateSerializer,
    InvitationSerializer,
    LoginSerializer,
    MemberRoleUpdateSerializer,
    MembershipSerializer,
    OrganizationCreateSerializer,
    OrganizationSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    RegisterSerializer,
    ResendVerificationSerializer,
    UserSerializer,
    VerifyEmailSerializer,
)

# A fixed hash used to equalise timing when the account does not exist.
_DUMMY_HASH = make_password('privai-timing-equaliser')


class AuthThrottle(SimpleRateThrottle):
    scope = 'auth'
    rate = '20/minute'

    def get_cache_key(self, request, view):
        return self.cache_format % {
            'scope': self.scope,
            'ident': services.client_ip(request),
        }


def _tokens_for(user):
    refresh = RefreshToken.for_user(user)
    return {'access': str(refresh.access_token), 'refresh': str(refresh)}


def _org_for_member(request, org_id):
    """Backward-compatible alias for the shared tenant resolver."""
    return organization_for_member(request, org_id)


# ---------------------------------------------------------------------------
# Registration and email verification
# ---------------------------------------------------------------------------

class RegisterView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (AuthThrottle,)

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        user = User.objects.create_user(
            email=data['email'],
            password=data['password'],
            first_name=data['first_name'],
            last_name=data['last_name'],
        )
        services.issue_email_verification(user)
        return Response(
            {
                'detail': 'Check your email to verify your account.',
                'user': UserSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class VerifyEmailView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = services.verify_email(serializer.validated_data['token'])
        return Response(
            {'detail': 'Email verified.', 'user': UserSerializer(user).data, **_tokens_for(user)},
            status=status.HTTP_200_OK,
        )


class ResendVerificationView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (AuthThrottle,)

    def post(self, request):
        serializer = ResendVerificationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.resend_verification(serializer.validated_data['email'])
        return Response(
            {'detail': 'If that account needs verification, an email was sent.'},
            status=status.HTTP_202_ACCEPTED,
        )


# ---------------------------------------------------------------------------
# Login and logout
# ---------------------------------------------------------------------------

class LoginView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (AuthThrottle,)
    browser_session = False

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']
        password = serializer.validated_data['password']

        ip = services.client_ip(request)
        if services.login_is_blocked(email, ip):
            raise ApiError(
                RATE_LIMITED,
                'Too many failed attempts. Try again later.',
                status.HTTP_429_TOO_MANY_REQUESTS,
            )

        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            check_password(password, _DUMMY_HASH)
            services.record_login_attempt(request, email, successful=False)
            raise ApiError(
                INVALID_CREDENTIALS, 'Invalid email or password.',
                status.HTTP_401_UNAUTHORIZED,
            )

        if not user.check_password(password):
            services.record_login_attempt(request, email, successful=False)
            raise ApiError(
                INVALID_CREDENTIALS, 'Invalid email or password.',
                status.HTTP_401_UNAUTHORIZED,
            )

        if not user.is_active or user.email_verified_at is None:
            raise ApiError(
                EMAIL_UNVERIFIED,
                'Verify your email address before signing in.',
                status.HTTP_403_FORBIDDEN,
            )

        services.record_login_attempt(request, email, successful=True)
        payload = {'user': UserSerializer(user).data}
        if self.browser_session:
            session_login(request, user)
        else:
            payload.update(_tokens_for(user))
        return Response(payload, status=status.HTTP_200_OK)


@method_decorator(csrf_protect, name='dispatch')
class SessionLoginView(LoginView):
    browser_session = True


class LogoutView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        # JWTs are stateless; clients discard them. Session logout is explicit.
        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(csrf_protect, name='dispatch')
class SessionLogoutView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        session_logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(ensure_csrf_cookie, name='dispatch')
class CsrfTokenView(APIView):
    """Issue the CSRF cookie for cookie-authenticated browser clients.

    The SPA calls this once on boot, before the first unsafe request. The
    token itself is read from the non-HttpOnly ``csrftoken`` cookie and sent
    back in the ``X-CSRFToken`` header.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request):
        return Response({'detail': 'CSRF cookie set.'})


# ---------------------------------------------------------------------------
# Password reset
# ---------------------------------------------------------------------------

class PasswordResetRequestView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (AuthThrottle,)

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.request_password_reset(serializer.validated_data['email'])
        return Response(
            {'detail': 'If that account exists, a reset email was sent.'},
            status=status.HTTP_202_ACCEPTED,
        )


class PasswordResetConfirmView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (AuthThrottle,)

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.reset_password(
            serializer.validated_data['token'],
            serializer.validated_data['new_password'],
        )
        return Response(
            {'detail': 'Password updated.'}, status=status.HTTP_200_OK
        )


# ---------------------------------------------------------------------------
# Current user
# ---------------------------------------------------------------------------

class MeView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        memberships = Membership.objects.filter(user=request.user).select_related(
            'organization'
        )
        return Response(
            {
                'user': UserSerializer(request.user).data,
                'memberships': MembershipSerializer(memberships, many=True).data,
            }
        )


# ---------------------------------------------------------------------------
# Organizations
# ---------------------------------------------------------------------------

class OrganizationListCreateView(generics.ListCreateAPIView):
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        return Organization.objects.filter(
            memberships__user=self.request.user
        ).distinct().order_by('name')

    def get_serializer_class(self):
        return (
            OrganizationCreateSerializer
            if self.request.method == 'POST'
            else OrganizationSerializer
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = services.create_organization(
            serializer.validated_data['name'], request.user
        )
        return Response(
            OrganizationSerializer(organization, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class OrganizationDetailView(generics.RetrieveAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = OrganizationSerializer

    def get_object(self):
        organization, _ = _org_for_member(self.request, self.kwargs['org_id'])
        return organization


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------

class OrganizationMemberListView(generics.ListAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = MembershipSerializer

    def get_queryset(self):
        organization, _ = _org_for_member(self.request, self.kwargs['org_id'])
        return Membership.objects.filter(organization=organization).select_related(
            'user'
        ).order_by('user__email')


class OrganizationMemberDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def patch(self, request, org_id, user_id):
        organization, _ = _org_for_member(request, org_id)
        require_role(request.user, organization, Membership.ROLE_ADMINISTRATOR)
        member = get_object_or_404(User, pk=user_id)
        serializer = MemberRoleUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = services.change_member_role(
            organization, member, serializer.validated_data['role']
        )
        return Response(MembershipSerializer(membership).data)

    def delete(self, request, org_id, user_id):
        organization, _ = _org_for_member(request, org_id)
        require_role(request.user, organization, Membership.ROLE_ADMINISTRATOR)
        member = get_object_or_404(User, pk=user_id)
        services.remove_member(organization, member)
        return Response(status=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------

class OrganizationInvitationListCreateView(generics.ListCreateAPIView):
    permission_classes = (IsAuthenticated,)

    def get_organization(self):
        organization, _ = _org_for_member(self.request, self.kwargs['org_id'])
        return organization

    def get_queryset(self):
        organization = self.get_organization()
        require_role(
            self.request.user, organization, Membership.ROLE_ADMINISTRATOR
        )
        return organization.invitations.order_by('-created_at')

    def get_serializer_class(self):
        return (
            InvitationCreateSerializer
            if self.request.method == 'POST'
            else InvitationSerializer
        )

    def create(self, request, *args, **kwargs):
        organization = self.get_organization()
        require_role(request.user, organization, Membership.ROLE_ADMINISTRATOR)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        invitation = services.invite_member(
            organization,
            serializer.validated_data['email'],
            serializer.validated_data['role'],
            request.user,
        )
        return Response(
            InvitationSerializer(invitation).data,
            status=status.HTTP_201_CREATED,
        )


class InvitationAcceptView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = InvitationAcceptSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = services.accept_invitation(
            request.user, serializer.validated_data['token']
        )
        return Response(
            {
                'detail': 'Invitation accepted.',
                'organization': OrganizationSerializer(
                    organization, context={'request': request}
                ).data,
            },
            status=status.HTTP_200_OK,
        )
