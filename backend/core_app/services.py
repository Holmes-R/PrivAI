"""Authentication, membership and invitation services.

All token values are secrets and must never be logged. Emails contain the
token; application logs contain only non-sensitive outcomes.
"""

import logging
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from billing_app import services as billing_services
from billing_app.models import QuotaReservation, UsageRecord

from .errors import ApiError, CONFLICT, INVALID_TOKEN, TOKEN_EXPIRED, VALIDATION_ERROR
from .models import (
    EmailVerification,
    LoginAttempt,
    Membership,
    Organization,
    OrganizationInvitation,
    PasswordResetToken,
    User,
)

logger = logging.getLogger(__name__)


def _cfg(name, default):
    return getattr(settings, name, default)


def _new_token():
    return secrets.token_urlsafe(32)


def client_ip(request):
    """Return the peer address. Forwarded headers are not trusted here."""
    return request.META.get('REMOTE_ADDR') or '0.0.0.0'


# ---------------------------------------------------------------------------
# Email verification
# ---------------------------------------------------------------------------

def issue_email_verification(user):
    """Create a fresh verification token and email it. Returns the token."""
    now = timezone.now()
    expires = now + timedelta(
        hours=_cfg('EMAIL_VERIFICATION_TOKEN_LIFETIME_HOURS', 24)
    )
    EmailVerification.objects.filter(
        user=user, verified_at__isnull=True
    ).update(expires_at=now)

    token = _new_token()
    EmailVerification.objects.create(user=user, token=token, expires_at=expires)
    _send_verification_email(user, token)
    return token


def _send_verification_email(user, token):
    subject = 'Verify your PrivAI email address'
    message = (
        'Confirm your email address to finish creating your PrivAI account.\n\n'
        f'Verification token: {token}\n\n'
        'If you did not create this account you can ignore this message.'
    )
    try:
        send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email])
    except Exception:  # pragma: no cover - transport failure only
        logger.warning('verification_email_send_failed user=%s', user.pk)


def verify_email(token):
    """Consume a verification token and activate the account."""
    record = EmailVerification.objects.filter(token=token).first()
    if record is None or record.verified_at is not None:
        raise ApiError(INVALID_TOKEN, 'This verification link is not valid.')
    if record.expires_at <= timezone.now():
        raise ApiError(TOKEN_EXPIRED, 'This verification link has expired.')

    with transaction.atomic():
        record.verified_at = timezone.now()
        record.save(update_fields=['verified_at'])
        user = record.user
        user.email_verified_at = timezone.now()
        user.is_active = True
        user.save(update_fields=['email_verified_at', 'is_active'])
    return user


def resend_verification(email):
    """Re-issue a verification email without revealing account existence."""
    user = User.objects.filter(email__iexact=email).first()
    if user is not None and user.email_verified_at is None:
        issue_email_verification(user)


# ---------------------------------------------------------------------------
# Password reset
# ---------------------------------------------------------------------------

def request_password_reset(email):
    """Email a reset token if the account exists. Never reveals existence."""
    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if user is None:
        return

    now = timezone.now()
    expires = now + timedelta(
        hours=_cfg('PASSWORD_RESET_TOKEN_LIFETIME_HOURS', 2)
    )
    PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(
        used_at=now
    )
    token = _new_token()
    PasswordResetToken.objects.create(user=user, token=token, expires_at=expires)

    try:
        send_mail(
            'Reset your PrivAI password',
            (
                'Use the token below to choose a new password.\n\n'
                f'Reset token: {token}\n\n'
                'If you did not request a reset you can ignore this message.'
            ),
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )
    except Exception:  # pragma: no cover - transport failure only
        logger.warning('password_reset_email_send_failed user=%s', user.pk)


def reset_password(token, new_password):
    """Validate a reset token and set a new password."""
    record = PasswordResetToken.objects.filter(token=token).first()
    if record is None or record.used_at is not None:
        raise ApiError(INVALID_TOKEN, 'This reset link is not valid.')
    if record.expires_at <= timezone.now():
        raise ApiError(TOKEN_EXPIRED, 'This reset link has expired.')

    user = record.user
    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        raise ApiError(VALIDATION_ERROR, ' '.join(exc.messages)) from exc

    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=['password'])
        record.used_at = timezone.now()
        record.save(update_fields=['used_at'])
    return user


# ---------------------------------------------------------------------------
# Login attempt tracking (brute-force protection)
# ---------------------------------------------------------------------------

def record_login_attempt(request, email, successful):
    LoginAttempt.objects.create(
        email=(email or '')[:255],
        ip_address=client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
        successful=successful,
    )


def login_is_blocked(email, ip):
    """True when too many recent failures exist for this email or address."""
    window_start = timezone.now() - timedelta(
        minutes=_cfg('LOGIN_ATTEMPT_WINDOW_MINUTES', 15)
    )
    max_attempts = _cfg('MAX_LOGIN_ATTEMPTS', 5)

    recent = LoginAttempt.objects.filter(
        created_at__gte=window_start, successful=False
    )
    email_failures = recent.filter(email__iexact=email).count()
    ip_failures = recent.filter(ip_address=ip).count()
    return email_failures >= max_attempts or ip_failures >= max_attempts


# ---------------------------------------------------------------------------
# Organizations and membership
# ---------------------------------------------------------------------------

def _unique_slug(name):
    base = slugify(name)[:50] or 'organization'
    candidate = base
    suffix = 2
    while Organization.objects.filter(slug=candidate).exists():
        candidate = f'{base}-{suffix}'
        suffix += 1
    return candidate


def create_organization(name, owner):
    """Create an organization and its owner membership atomically."""
    name = (name or '').strip()
    if not name:
        raise ApiError(VALIDATION_ERROR, 'Organization name is required.')

    with transaction.atomic():
        org = Organization.objects.create(name=name, slug=_unique_slug(name))
        Membership.objects.create(
            organization=org, user=owner, role=Membership.ROLE_OWNER
        )
    return org


def membership_for(user, organization):
    return Membership.objects.filter(user=user, organization=organization).first()


def remove_member(organization, member):
    """Remove a member, refusing to orphan the organization."""
    with transaction.atomic():
        locked = list(
            Membership.objects.select_for_update().filter(organization=organization)
        )
        target = next((m for m in locked if m.user_id == member.pk), None)
        if target is None:
            raise ApiError('not_found', 'That person is not a member.', 404)
        if target.role == Membership.ROLE_OWNER:
            owners = [m for m in locked if m.role == Membership.ROLE_OWNER]
            if len(owners) <= 1:
                raise ApiError(
                    CONFLICT,
                    'An organization must keep at least one owner.',
                    409,
                )
        target.delete()
    billing_services.record_usage_delta(
        organization, UsageRecord.METRIC_ACTIVE_AGENTS, -1
    )


def change_member_role(organization, member, new_role):
    valid = {choice for choice, _ in Membership.ROLE_CHOICES}
    if new_role not in valid:
        raise ApiError(VALIDATION_ERROR, 'Unknown role.')

    with transaction.atomic():
        locked = list(
            Membership.objects.select_for_update().filter(organization=organization)
        )
        target = next((m for m in locked if m.user_id == member.pk), None)
        if target is None:
            raise ApiError('not_found', 'That person is not a member.', 404)
        if target.role == Membership.ROLE_OWNER and new_role != Membership.ROLE_OWNER:
            owners = [m for m in locked if m.role == Membership.ROLE_OWNER]
            if len(owners) <= 1:
                raise ApiError(
                    CONFLICT,
                    'An organization must keep at least one owner.',
                    409,
                )
        target.role = new_role
        target.save(update_fields=['role', 'updated_at'])
    return target


# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------

def invite_member(organization, email, role, invited_by):
    """Create a single-use invitation for an email address."""
    email = User.objects.normalize_email(email).lower()
    valid = {choice for choice, _ in Membership.ROLE_CHOICES}
    if role not in valid:
        raise ApiError(VALIDATION_ERROR, 'Unknown role.')

    if Membership.objects.filter(
        organization=organization, user__email__iexact=email
    ).exists():
        raise ApiError(CONFLICT, 'That person is already a member.', 409)

    if OrganizationInvitation.objects.filter(
        organization=organization, email__iexact=email, accepted_at__isnull=True
    ).exists():
        raise ApiError(CONFLICT, 'An invitation is already pending.', 409)

    expires = timezone.now() + timedelta(
        days=_cfg('INVITATION_TOKEN_LIFETIME_DAYS', 7)
    )
    invitation_id = uuid.uuid4()
    reservation = billing_services.reserve_quota(
        organization,
        QuotaReservation.RESOURCE_SEAT,
        1,
        reference_type='invitation',
        reference_id=invitation_id,
    )
    try:
        invitation = OrganizationInvitation.objects.create(
            id=invitation_id,
            organization=organization,
            email=email,
            role=role,
            token=_new_token(),
            invited_by=invited_by,
            expires_at=expires,
        )
    except Exception:
        billing_services.release_quota(reservation.pk)
        raise

    try:
        send_mail(
            f'You have been invited to {organization.name} on PrivAI',
            (
                f'{invited_by.get_full_name() or invited_by.email} invited you '
                f'to join {organization.name} as {role}.\n\n'
                f'Invitation token: {invitation.token}\n\n'
                'If you were not expecting this you can ignore the message.'
            ),
            settings.DEFAULT_FROM_EMAIL,
            [email],
        )
    except Exception:  # pragma: no cover - transport failure only
        logger.warning('invitation_email_send_failed org=%s', organization.pk)

    return invitation


def accept_invitation(user, token):
    """Accept an invitation; the account email must match the invitation."""
    with transaction.atomic():
        invitation = (
            OrganizationInvitation.objects.select_for_update()
            .filter(token=token)
            .first()
        )
        if invitation is None or invitation.accepted_at is not None:
            raise ApiError(INVALID_TOKEN, 'This invitation is not valid.')
        if invitation.expires_at <= timezone.now():
            raise ApiError(TOKEN_EXPIRED, 'This invitation has expired.')
        if invitation.email.lower() != user.email.lower():
            raise ApiError(
                'permission_denied',
                'This invitation was issued for a different email address.',
                403,
            )

        existing = Membership.objects.filter(
            organization=invitation.organization, user=user
        ).first()
        if existing is not None:
            existing.role = invitation.role
            existing.save(update_fields=['role', 'updated_at'])
            billing_services.release_reference(
                invitation.organization,
                QuotaReservation.RESOURCE_SEAT,
                'invitation',
                invitation.id,
            )
        else:
            reservation = billing_services.reserve_quota(
                invitation.organization,
                QuotaReservation.RESOURCE_SEAT,
                1,
                reference_type='invitation',
                reference_id=invitation.id,
            )
            Membership.objects.create(
                organization=invitation.organization,
                user=user,
                role=invitation.role,
            )
            billing_services.settle_quota(
                reservation.pk, reservation.amount_reserved
            )
        invitation.accepted_at = timezone.now()
        invitation.accepted_by = user
        invitation.save(update_fields=['accepted_at', 'accepted_by'])
    return invitation.organization
