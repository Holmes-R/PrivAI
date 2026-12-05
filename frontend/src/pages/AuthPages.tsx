import { useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { api, ensureCsrf, errorMessage, fieldError } from '../lib/api'
import { useLogin } from '../hooks/useSession'
import { Button, ErrorBanner, TextInput } from '../components/ui'

interface LocationState {
  from?: string
}

export function LoginPage() {
  const login = useLogin()
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const from = (location.state as LocationState | null)?.from ?? '/'

  function submit(event: FormEvent) {
    event.preventDefault()
    login.mutate(
      { email, password },
      { onSuccess: () => navigate(from, { replace: true }) },
    )
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <div className="brand brand-auth">
          <span className="brand-mark" aria-hidden="true">
            P
          </span>
          <div>
            <strong>PrivAI</strong>
            <span className="brand-sub">Support knowledge</span>
          </div>
        </div>
        <p className="eyebrow">Welcome back</p>
        <h1>Sign in to your workspace</h1>
        <p className="page-subtitle">
          Draft support replies grounded in approved, release-specific
          knowledge.
        </p>
        {login.isError ? (
          <ErrorBanner message={errorMessage(login.error)} />
        ) : null}
        <form onSubmit={submit} className="stack">
          <TextInput
            label="Email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            error={fieldError(login.error, 'email')}
            required
          />
          <TextInput
            label="Password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            error={fieldError(login.error, 'password')}
            required
          />
          <Button
            type="submit"
            disabled={login.isPending}
            className="btn-block"
          >
            {login.isPending ? 'Signing in…' : 'Sign in'}
          </Button>
        </form>
        <p className="auth-footer">
          New to PrivAI? <Link to="/register">Create an account</Link>
        </p>
      </div>
    </div>
  )
}

interface RegisterValues {
  first_name: string
  last_name: string
  email: string
  password: string
}

const EMPTY_REGISTER: RegisterValues = {
  first_name: '',
  last_name: '',
  email: '',
  password: '',
}

export function RegisterPage() {
  const [values, setValues] = useState<RegisterValues>(EMPTY_REGISTER)
  const [error, setError] = useState<unknown>(null)
  const [pending, setPending] = useState(false)
  const [submittedEmail, setSubmittedEmail] = useState<string | null>(null)

  function update(field: keyof RegisterValues, value: string) {
    setValues((current) => ({ ...current, [field]: value }))
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setPending(true)
    setError(null)
    try {
      await ensureCsrf()
      await api.post('/auth/register/', values)
      setSubmittedEmail(values.email)
    } catch (caught) {
      setError(caught)
    } finally {
      setPending(false)
    }
  }

  if (submittedEmail) {
    return (
      <div className="auth-page">
        <div className="auth-card">
          <p className="eyebrow">Check your inbox</p>
          <h1>Verify your email</h1>
          <p className="page-subtitle">
            We sent a verification link to <strong>{submittedEmail}</strong>.
            You must verify the address before signing in. In local
            development the link is printed by the Django console email
            backend.
          </p>
          <Link className="btn btn-primary btn-block" to="/login">
            Back to sign in
          </Link>
        </div>
      </div>
    )
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <div className="brand brand-auth">
          <span className="brand-mark" aria-hidden="true">
            P
          </span>
          <div>
            <strong>PrivAI</strong>
            <span className="brand-sub">Support knowledge</span>
          </div>
        </div>
        <p className="eyebrow">Create account</p>
        <h1>Start your support workspace</h1>
        <p className="page-subtitle">
          Every account is verified by email. You will create an organization
          after signing in.
        </p>
        {error ? <ErrorBanner message={errorMessage(error)} /> : null}
        <form onSubmit={submit} className="stack">
          <div className="form-grid">
            <TextInput
              label="First name"
              autoComplete="given-name"
              value={values.first_name}
              onChange={(event) => update('first_name', event.target.value)}
              error={fieldError(error, 'first_name')}
              required
              maxLength={50}
            />
            <TextInput
              label="Last name"
              autoComplete="family-name"
              value={values.last_name}
              onChange={(event) => update('last_name', event.target.value)}
              error={fieldError(error, 'last_name')}
              required
              maxLength={50}
            />
          </div>
          <TextInput
            label="Email"
            type="email"
            autoComplete="email"
            value={values.email}
            onChange={(event) => update('email', event.target.value)}
            error={fieldError(error, 'email')}
            required
          />
          <TextInput
            label="Password"
            type="password"
            autoComplete="new-password"
            value={values.password}
            onChange={(event) => update('password', event.target.value)}
            error={fieldError(error, 'password')}
            hint="At least 8 characters. Use a long, unique passphrase."
            required
          />
          <Button type="submit" disabled={pending} className="btn-block">
            {pending ? 'Creating account…' : 'Create account'}
          </Button>
        </form>
        <p className="auth-footer">
          Already have an account? <Link to="/login">Sign in</Link>
        </p>
      </div>
    </div>
  )
}
