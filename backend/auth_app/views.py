from django.contrib.auth import authenticate, login, logout
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from rest_framework.authentication import SessionAuthentication
from rest_framework.throttling import SimpleRateThrottle
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from .models import UserProfile
from .serializer import LoginSerializer, UserDetailSerializer, UserRegisterSerializer


class LoginThrottle(SimpleRateThrottle):
    scope = "login"
    rate = "10/minute"

    def get_cache_key(self, request, view):
        # Use the peer address. Forwarded IPs require a trusted proxy configuration.
        return self.cache_format % {
            "scope": self.scope,
            "ident": request.META["REMOTE_ADDR"],
        }


class AccountResponseMixin:
    browser_session = False

    def account_response(self, request, user, response_status):
        data = {"user": UserDetailSerializer(user).data}
        if self.browser_session:
            login(request, user)
        else:
            refresh = RefreshToken.for_user(user)
            data.update(refresh=str(refresh), access=str(refresh.access_token))
        return Response(data, status=response_status)


class RegisterView(AccountResponseMixin, generics.CreateAPIView):
    queryset = UserProfile.objects.all()
    serializer_class = UserRegisterSerializer
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return self.account_response(request, user, status.HTTP_201_CREATED)


class LoginView(AccountResponseMixin, generics.GenericAPIView):
    throttle_classes = (LoginThrottle,)
    serializer_class = LoginSerializer
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        password = serializer.validated_data["password"]

        user = authenticate(request, email=email, password=password)
        if user is not None:
            return self.account_response(request, user, status.HTTP_200_OK)
        return Response(
            {"detail": "Invalid credentials"}, status=status.HTTP_401_UNAUTHORIZED
        )


@method_decorator(csrf_protect, name="dispatch")
class SessionLoginView(LoginView):
    browser_session = True


@method_decorator(csrf_protect, name="dispatch")
class SessionRegisterView(RegisterView):
    browser_session = True


class SessionLogoutView(generics.GenericAPIView):
    authentication_classes = (SessionAuthentication,)
    permission_classes = (IsAuthenticated,)

    def get_authenticate_header(self, request):
        return "Session"

    def post(self, request):
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserProfileView(generics.RetrieveUpdateAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = UserDetailSerializer

    def get_object(self):
        return self.request.user
