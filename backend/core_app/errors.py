"""Stable API error contract for the B2B product.

Every error response has the shape::

    {"error": {"code": "snake_case_code", "detail": "human readable", ...}}

Clients should branch on ``code`` rather than HTTP status or message text.
"""

from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

# Stable error codes used across the API.
VALIDATION_ERROR = 'validation_error'
AUTHENTICATION_REQUIRED = 'authentication_required'
INVALID_CREDENTIALS = 'invalid_credentials'
EMAIL_UNVERIFIED = 'email_unverified'
PERMISSION_DENIED = 'permission_denied'
NOT_FOUND = 'not_found'
RATE_LIMITED = 'rate_limited'
CONFLICT = 'conflict'
INVALID_TOKEN = 'invalid_token'
TOKEN_EXPIRED = 'token_expired'
SERVER_ERROR = 'server_error'


class ApiError(APIException):
    """Convenience exception carrying an explicit stable code."""

    def __init__(self, code, detail, status_code=status.HTTP_400_BAD_REQUEST):
        self.code = code
        self.status_code = status_code
        super().__init__(detail=detail)


def _status_code_to_error(status_code):
    return {
        status.HTTP_400_BAD_REQUEST: VALIDATION_ERROR,
        status.HTTP_401_UNAUTHORIZED: AUTHENTICATION_REQUIRED,
        status.HTTP_403_FORBIDDEN: PERMISSION_DENIED,
        status.HTTP_404_NOT_FOUND: NOT_FOUND,
        status.HTTP_409_CONFLICT: CONFLICT,
        status.HTTP_429_TOO_MANY_REQUESTS: RATE_LIMITED,
    }.get(status_code, SERVER_ERROR)


def api_exception_handler(exc, context):
    """Normalise DRF exceptions into the stable error envelope."""
    response = drf_exception_handler(exc, context)

    if response is None:
        return Response(
            {'error': {'code': SERVER_ERROR, 'detail': 'Internal server error.'}},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    data = response.data
    code = getattr(exc, 'code', None) or _status_code_to_error(response.status_code)

    if isinstance(data, dict) and 'detail' in data and len(data) == 1:
        detail = data['detail']
        payload = {'error': {'code': code, 'detail': str(detail)}}
    elif isinstance(data, dict):
        # Field validation errors: keep them machine-readable.
        payload = {
            'error': {
                'code': code,
                'detail': 'Request validation failed.',
                'fields': data,
            }
        }
    else:
        payload = {'error': {'code': code, 'detail': str(data)}}

    response.data = payload
    return response
