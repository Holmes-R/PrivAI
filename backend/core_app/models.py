"""
PrivAI B2B SaaS Platform - Core Models

Organizations, Users, Memberships, Authentication
"""
import uuid
from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.utils import timezone
from django.core.validators import RegexValidator


class OrganizationManager(models.Manager):
    """Manager for Organization model."""
    
    def create_organization(self, name, owner, slug=None):
        """Create organization and owner membership atomically."""
        from django.db import transaction
        
        if not slug:
            slug = name.lower().replace(' ', '-')[:60]
        
        with transaction.atomic():
            org = self.create(name=name, slug=slug)
            Membership.objects.create(
                organization=org,
                user=owner,
                role=Membership.ROLE_OWNER
            )
        return org


class Organization(models.Model):
    """Tenant boundary - SaaS billing and security isolation."""
    
    SUBSCRIPTION_TRIAL = 'trial'
    SUBSCRIPTION_ACTIVE = 'active'
    SUBSCRIPTION_PAST_DUE = 'past_due'
    SUBSCRIPTION_CANCELED = 'canceled'
    
    SUBSCRIPTION_STATUS_CHOICES = [
        (SUBSCRIPTION_TRIAL, 'Trial'),
        (SUBSCRIPTION_ACTIVE, 'Active'),
        (SUBSCRIPTION_PAST_DUE, 'Past Due'),
        (SUBSCRIPTION_CANCELED, 'Canceled'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=60, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)
    
    # Subscription
    subscription_status = models.CharField(
        max_length=20,
        choices=SUBSCRIPTION_STATUS_CHOICES,
        default=SUBSCRIPTION_TRIAL
    )
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    stripe_customer_id = models.CharField(max_length=100, unique=True, null=True, blank=True)
    
    objects = OrganizationManager()
    
    class Meta:
        db_table = 'organizations'
        ordering = ['name']
    
    def __str__(self):
        return self.name


class UserManager(BaseUserManager):
    """Manager for User model with email verification."""
    
    def create_user(self, email, password=None, **extra_fields):
        """Create user with email (unverified by default)."""
        if not email:
            raise ValueError('User must have an email address')
        
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user
    
    def create_superuser(self, email, password=None, **extra_fields):
        """Create superuser (staff, verified)."""
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        
        user = self.create_user(email, password, **extra_fields)
        user.email_verified_at = timezone.now()
        user.save(using=self._db)
        return user


class User(AbstractBaseUser, PermissionsMixin):
    """User account with email verification."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=255, unique=True)
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    
    # Django auth flags
    is_active = models.BooleanField(default=False)  # Requires email verification
    is_staff = models.BooleanField(default=False)
    
    # Email verification
    email_verified_at = models.DateTimeField(null=True, blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    objects = UserManager()
    
    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['first_name', 'last_name']
    
    class Meta:
        db_table = 'users'
        ordering = ['email']
    
    def __str__(self):
        return self.email
    
    def get_full_name(self):
        return f'{self.first_name} {self.last_name}'.strip()
    
    def get_short_name(self):
        return self.first_name


class EmailVerification(models.Model):
    """Email verification token."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='email_verifications')
    token = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        db_table = 'email_verifications'
        ordering = ['-created_at']
    
    def __str__(self):
        return f'Verification for {self.user.email}'
    
    def is_valid(self):
        """Check if token is valid (not expired, not used)."""
        return (
            self.verified_at is None and
            timezone.now() < self.expires_at
        )


class PasswordResetToken(models.Model):
    """Password reset token."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='password_resets')
    token = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        db_table = 'password_reset_tokens'
        ordering = ['-created_at']
    
    def __str__(self):
        return f'Password reset for {self.user.email}'
    
    def is_valid(self):
        """Check if token is valid (not expired, not used)."""
        return (
            self.used_at is None and
            timezone.now() < self.expires_at
        )


class LoginAttempt(models.Model):
    """Login attempt tracking for brute-force protection."""
    
    id = models.BigAutoField(primary_key=True)
    email = models.EmailField(max_length=255, db_index=True)
    ip_address = models.GenericIPAddressField()
    user_agent = models.TextField(blank=True)
    successful = models.BooleanField()
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    
    class Meta:
        db_table = 'login_attempts'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['email', 'created_at'],
                name='login_attempts_email_created_idx',
            ),
        ]
    
    def __str__(self):
        status = 'successful' if self.successful else 'failed'
        return f'{status} login for {self.email} from {self.ip_address}'


class Membership(models.Model):
    """Organization membership with role."""
    
    ROLE_OWNER = 'owner'
    ROLE_ADMINISTRATOR = 'administrator'
    ROLE_KNOWLEDGE_MANAGER = 'knowledge_manager'
    ROLE_SUPPORT_AGENT = 'support_agent'
    
    ROLE_CHOICES = [
        (ROLE_OWNER, 'Owner'),
        (ROLE_ADMINISTRATOR, 'Administrator'),
        (ROLE_KNOWLEDGE_MANAGER, 'Knowledge Manager'),
        (ROLE_SUPPORT_AGENT, 'Support Agent'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='memberships'
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='memberships'
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'memberships'
        ordering = ['organization', 'user']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'user'],
                name='unique_membership_per_org_user'
            )
        ]
    
    def __str__(self):
        return f'{self.user.email} in {self.organization.name} as {self.get_role_display()}'


class OrganizationInvitation(models.Model):
    """Organization invitation with token."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='invitations'
    )
    email = models.EmailField(max_length=255)
    role = models.CharField(
        max_length=20,
        choices=Membership.ROLE_CHOICES,
        default=Membership.ROLE_SUPPORT_AGENT
    )
    token = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='sent_invitations'
    )
    accepted_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='accepted_invitations'
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    
    class Meta:
        db_table = 'organization_invitations'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'email'],
                condition=models.Q(accepted_at__isnull=True),
                name='unique_open_invitation_per_org_email'
            )
        ]
    
    def __str__(self):
        return f'{self.email} invited to {self.organization.name} as {self.get_role_display()}'
    
    def is_valid(self):
        """Check if invitation is valid (not expired, not accepted)."""
        return (
            self.accepted_at is None and
            timezone.now() < self.expires_at
        )
