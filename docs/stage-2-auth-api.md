# Stage 2 — Authentication, Organizations & Tenant Isolation

**Status:** implemented (backend); runtime verification pending (Django not installed in the build environment)

Run the new product with its own settings module so it owns `AUTH_USER_MODEL`:

```bash
cd backend
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b python manage.py migrate
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b python manage.py test core_app
# or
python manage_b2b.py migrate
```

The legacy application keeps `manage.py` + `privai_django.settings` and remains
operational. The two settings modules must point at **separate databases**
during migration rehearsal.

---

## Roles and permission matrix

Roles are hierarchical. A higher role implies every capability of the roles
below it.

| Rank | Role | Typical use |
| --- | --- | --- |
| 40 | `owner` | Tenant ownership, billing, deletion, ownership transfer |
| 30 | `administrator` | Manage members, invitations, settings |
| 20 | `knowledge_manager` | Approve knowledge, resolve impact reviews and gaps |
| 10 | `support_agent` | Draft replies, run playbooks, give feedback |

| Capability | agent | knowledge_manager | administrator | owner |
| --- | :---: | :---: | :---: | :---: |
| Read organization + members | ✅ | ✅ | ✅ | ✅ |
| Create support cases / drafts | ✅ | ✅ | ✅ | ✅ |
| Upload knowledge (draft) | ✅ | ✅ | ✅ | ✅ |
| Approve / expire knowledge | ❌ | ✅ | ✅ | ✅ |
| Resolve change-impact reviews | ❌ | ✅ | ✅ | ✅ |
| Invite members | ❌ | ❌ | ✅ | ✅ |
| Change member roles | ❌ | ❌ | ✅ | ✅ |
| Remove members | ❌ | ❌ | ✅ | ✅ |
| Manage billing / subscription | ❌ | ❌ | ❌ | ✅ |
| Delete organization | ❌ | ❌ | ❌ | ✅ |

Enforcement lives in `core_app/permissions.py` (`ROLE_RANK`, `require_role`,
`has_min_role`). Every queryset that returns tenant data must be filtered by
membership; the organization resolver returns **404** for non-members so
organization existence is never disclosed.

---

## Authentication endpoints (`/api/v2/auth/`)

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `register/` | public | Create unverified account, email verification token |
| POST | `verify-email/` | public | Consume token, activate account, return tokens |
| POST | `resend-verification/` | public | Re-issue verification email (no existence disclosure) |
| POST | `login/` | public | Password login → JWT access + refresh |
| POST | `session/login/` | public + CSRF | Browser session login |
| GET | `csrf/` | public | Set the `csrftoken` cookie for the SPA |
| POST | `logout/` | required | JWT clients discard tokens |
| POST | `session/logout/` | required + CSRF | Destroy browser session |
| POST | `password-reset/` | public | Email reset token (no existence disclosure) |
| POST | `password-reset/confirm/` | public | Set new password, single-use token |
| GET | `me/` | required | Current user + memberships |

Security properties:

- `User.is_active` is **False** until email verification succeeds.
- Login checks the password before revealing `email_unverified`, so account
  state is not disclosed to someone without the password.
- Brute force: failed attempts are recorded in `login_attempts`; at
  `MAX_LOGIN_ATTEMPTS` within `LOGIN_ATTEMPT_WINDOW_MINUTES` for the email **or**
  the peer IP, login returns `429 rate_limited`.
- Tokens are single-use and expiring; token values are never logged.
- Passwords are validated with Django's configured validators (min length 8).

## Organization endpoints (`/api/v2/`)

| Method | Path | Min role |
| --- | --- | --- |
| GET | `organizations/` | any member (list is scoped) |
| POST | `organizations/` | any authenticated user (becomes owner) |
| GET | `organizations/<id>/` | any member (else 404) |
| GET | `organizations/<id>/members/` | any member |
| PATCH | `organizations/<id>/members/<user_id>/` | administrator |
| DELETE | `organizations/<id>/members/<user_id>/` | administrator |
| GET | `organizations/<id>/invitations/` | administrator |
| POST | `organizations/<id>/invitations/` | administrator |
| POST | `invitations/accept/` | authenticated; email must match |

Invariants:

- An organization always retains at least one owner (removal/demotion returns
  `409 conflict`).
- Invitations are single-use, expire, and are bound to the invited email.
- `owner` cannot be granted by invitation; ownership transfer is explicit.

## Error contract

```json
{"error": {"code": "invalid_credentials", "detail": "Invalid email or password."}}
```

Validation failures add `fields`. Stable codes: `validation_error`,
`authentication_required`, `invalid_credentials`, `email_unverified`,
`permission_denied`, `not_found`, `rate_limited`, `conflict`, `invalid_token`,
`token_expired`, `server_error`.

## Tests

`core_app/tests.py` covers: registration + duplicate/weak password rejection,
login blocked before verification, single-use and expired verification tokens,
successful login, wrong password, brute-force lockout, password reset flow,
unknown-email non-disclosure, organization creation → owner membership,
cross-tenant 404 isolation, scoped listing, agent-cannot-invite, owner-can-invite,
last-owner protection, and invitation email binding.

## Known gaps (tracked for later stages)

- JWT access tokens are not revoked on logout or password reset; short
  lifetimes bound the window. Refresh-token blacklisting is a Stage 8 item.
- Rate limiting uses Django's default local-memory cache; a shared cache is
  required before multi-process deployment.
- Email delivery is console-backed by default; SMTP/provider configuration is
  external setup.
