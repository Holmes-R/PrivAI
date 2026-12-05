import { useState, type FormEvent } from 'react'
import { NavLink, Outlet, useNavigate, useParams } from 'react-router-dom'
import { errorMessage } from '../lib/api'
import {
  ROLE_LABEL,
  useCreateOrganization,
  useLogout,
  useOrganizations,
} from '../hooks/useSession'
import type { MeResponse } from '../types'
import { Badge, Button, ErrorBanner, LoadingPage, TextInput } from './ui'

const NAV_ITEMS = [
  { to: '', label: 'Overview', end: true },
  { to: 'products', label: 'Products' },
  { to: 'customers', label: 'Customers' },
  { to: 'knowledge', label: 'Knowledge' },
  { to: 'cases', label: 'Cases' },
]

function Onboarding() {
  const createOrganization = useCreateOrganization()
  const navigate = useNavigate()
  const [name, setName] = useState('')

  function submit(event: FormEvent) {
    event.preventDefault()
    createOrganization.mutate(name, {
      onSuccess: (organization) => navigate(`/orgs/${organization.id}`),
    })
  }

  return (
    <div className="onboarding">
      <div className="onboarding-card">
        <p className="eyebrow">First step</p>
        <h1>Create your support workspace</h1>
        <p className="page-subtitle">
          An organization is the security and billing boundary for products,
          customers and knowledge. You become its owner.
        </p>
        {createOrganization.isError ? (
          <ErrorBanner message={errorMessage(createOrganization.error)} />
        ) : null}
        <form onSubmit={submit} className="stack">
          <TextInput
            label="Organization name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Acme Support"
            required
            maxLength={120}
          />
          <Button type="submit" disabled={createOrganization.isPending || !name.trim()}>
            {createOrganization.isPending ? 'Creating…' : 'Create organization'}
          </Button>
        </form>
      </div>
    </div>
  )
}

export function AppShell({ me }: { me: MeResponse }) {
  const organizations = useOrganizations()
  const logout = useLogout()
  const navigate = useNavigate()
  const params = useParams()
  const orgId = params.orgId ?? ''
  const current = organizations.data?.find((row) => row.id === orgId)
  const initials =
    `${me.user.first_name.charAt(0)}${me.user.last_name.charAt(0)}`.toUpperCase()

  async function signOut() {
    await logout.mutateAsync()
    navigate('/login', { replace: true })
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            P
          </span>
          <div>
            <strong>PrivAI</strong>
            <span className="brand-sub">Support knowledge</span>
          </div>
        </div>

        {organizations.isLoading ? (
          <div className="sidebar-loading">
            <span className="spinner" aria-hidden="true" /> Loading…
          </div>
        ) : null}

        {organizations.data && organizations.data.length > 0 ? (
          <div className="org-switcher">
            <label htmlFor="org-switcher">Workspace</label>
            <select
              id="org-switcher"
              value={orgId}
              onChange={(event) => {
                if (event.target.value) {
                  navigate(`/orgs/${event.target.value}`)
                }
              }}
            >
              {organizations.data.map((organization) => (
                <option key={organization.id} value={organization.id}>
                  {organization.name}
                </option>
              ))}
            </select>
            {current?.role ? (
              <p className="org-role">
                <Badge tone="accent">{ROLE_LABEL[current.role]}</Badge>
              </p>
            ) : null}
          </div>
        ) : null}

        {orgId ? (
          <nav className="sidebar-nav" aria-label="Workspace">
            {NAV_ITEMS.map((item) => (
              <NavLink
                key={item.label}
                to={`/orgs/${orgId}/${item.to}`}
                end={item.end}
                className={({ isActive }) =>
                  isActive ? 'nav-link nav-link-active' : 'nav-link'
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>
        ) : null}

        <div className="sidebar-footer">
          <div className="avatar" aria-hidden="true">
            {initials}
          </div>
          <div className="sidebar-user">
            <strong>
              {me.user.first_name} {me.user.last_name}
            </strong>
            <span>{me.user.email}</span>
          </div>
          <Button
            variant="ghost"
            className="sidebar-signout"
            onClick={signOut}
            disabled={logout.isPending}
          >
            {logout.isPending ? 'Signing out…' : 'Sign out'}
          </Button>
        </div>
      </aside>

      <main id="main-content" className="main">
        {organizations.isError ? (
          <ErrorBanner message={errorMessage(organizations.error)} />
        ) : null}
        {organizations.isLoading ? <LoadingPage /> : null}
        {organizations.data && organizations.data.length === 0 ? (
          <Onboarding />
        ) : null}
        {organizations.data && organizations.data.length > 0 ? (
          <Outlet />
        ) : null}
      </main>
    </div>
  )
}
