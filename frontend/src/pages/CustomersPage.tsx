import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  useAllReleases,
  useCustomer,
  useCustomers,
  useDeploymentTypes,
  useEnvironments,
  useOrgInvalidate,
  usePlans,
} from '../hooks/useCatalog'
import { useOrg } from '../hooks/useSession'
import { api, errorMessage, fieldError } from '../lib/api'
import type { CustomerEnvironment } from '../types'
import {
  Badge,
  Button,
  Card,
  DialogShell,
  EmptyState,
  ErrorBanner,
  FormActions,
  LoadingPage,
  PageHeader,
  Select,
  TextArea,
  TextInput,
} from '../components/ui'

interface CustomerForm {
  name: string
  external_id: string
  notes: string
}

const EMPTY_CUSTOMER: CustomerForm = {
  name: '',
  external_id: '',
  notes: '',
}

export function CustomersPage() {
  const { orgId = '' } = useParams()
  const { organization, can, isLoading } = useOrg(orgId)
  const customers = useCustomers(orgId)
  const invalidate = useOrgInvalidate(orgId)
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState<CustomerForm>(EMPTY_CUSTOMER)

  const createCustomer = useMutation({
    mutationFn: async (payload: CustomerForm) => {
      const { data } = await api.post(
        `/organizations/${orgId}/customers/`,
        {
          name: payload.name,
          external_id: payload.external_id || null,
          notes: payload.notes,
        },
      )
      return data
    },
    onSuccess: async () => {
      setOpen(false)
      setForm(EMPTY_CUSTOMER)
      await invalidate()
    },
  })

  if (isLoading || customers.isLoading) {
    return <LoadingPage />
  }

  if (!organization) {
    return (
      <EmptyState
        title="Workspace not found"
        description="You are not a member of this organization."
        action={<Link to="/">Go to your workspace</Link>}
      />
    )
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    createCustomer.mutate(form)
  }

  return (
    <div className="page">
      <PageHeader
        eyebrow={organization.name}
        title="Customer accounts"
        description="Customers own environments pinned to a product release. Customer-visible knowledge can be restricted to named accounts."
        actions={
          can('support_agent') ? (
            <Button onClick={() => setOpen(true)}>New customer</Button>
          ) : null
        }
      />

      {customers.isError ? (
        <ErrorBanner message={errorMessage(customers.error)} />
      ) : null}

      {(customers.data ?? []).length === 0 ? (
        <EmptyState
          title="No customer accounts"
          description="Add a customer, then create its production or staging environment."
          action={
            can('support_agent') ? (
              <Button onClick={() => setOpen(true)}>Add customer</Button>
            ) : undefined
          }
        />
      ) : (
        <Card>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Customer</th>
                  <th scope="col">External ID</th>
                  <th scope="col">Status</th>
                  <th scope="col">
                    <span className="sr-only">Open</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {(customers.data ?? []).map((customer) => (
                  <tr key={customer.id}>
                    <td>
                      <Link
                        to={`/orgs/${orgId}/customers/${customer.id}`}
                        className="record-title"
                      >
                        {customer.name}
                      </Link>
                      {customer.notes ? (
                        <p className="quiet table-note">{customer.notes}</p>
                      ) : null}
                    </td>
                    <td className="mono">{customer.external_id || '—'}</td>
                    <td>
                      <Badge tone={customer.is_active ? 'success' : 'neutral'}>
                        {customer.is_active ? 'Active' : 'Inactive'}
                      </Badge>
                    </td>
                    <td className="table-actions">
                      <Link
                        className="btn btn-ghost"
                        to={`/orgs/${orgId}/customers/${customer.id}`}
                      >
                        Environments
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <DialogShell
        open={open}
        onClose={() => setOpen(false)}
        title="New customer account"
      >
        {createCustomer.isError ? (
          <ErrorBanner message={errorMessage(createCustomer.error)} />
        ) : null}
        <form onSubmit={submit} className="stack">
          <TextInput
            label="Name"
            value={form.name}
            onChange={(event) =>
              setForm({ ...form, name: event.target.value })
            }
            error={fieldError(createCustomer.error, 'name')}
            maxLength={120}
            required
          />
          <TextInput
            label="External ID"
            value={form.external_id}
            onChange={(event) =>
              setForm({ ...form, external_id: event.target.value })
            }
            error={fieldError(createCustomer.error, 'external_id')}
            hint="Optional CRM or billing reference, unique in this workspace."
            maxLength={100}
          />
          <TextArea
            label="Notes"
            value={form.notes}
            onChange={(event) =>
              setForm({ ...form, notes: event.target.value })
            }
            rows={3}
          />
          <FormActions>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={createCustomer.isPending}>
              {createCustomer.isPending ? 'Creating…' : 'Create customer'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>
    </div>
  )
}

interface EnvironmentForm {
  product: string
  release: string
  subscription_plan: string
  deployment_type: string
  name: string
  is_primary: boolean
  notes: string
}

const EMPTY_ENVIRONMENT: EnvironmentForm = {
  product: '',
  release: '',
  subscription_plan: '',
  deployment_type: '',
  name: '',
  is_primary: false,
  notes: '',
}

export function CustomerDetailPage() {
  const { orgId = '', customerId = '' } = useParams()
  const { organization, can, isLoading } = useOrg(orgId)
  const customer = useCustomer(orgId, customerId)
  const environments = useEnvironments(orgId, customerId)
  const catalog = useAllReleases(orgId)
  const plans = usePlans(orgId)
  const deployments = useDeploymentTypes(orgId)
  const invalidate = useOrgInvalidate(orgId)
  const queryClient = useQueryClient()
  const [editingCustomer, setEditingCustomer] = useState(false)
  const [customerForm, setCustomerForm] = useState<CustomerForm>(EMPTY_CUSTOMER)
  const [environmentOpen, setEnvironmentOpen] = useState(false)
  const [editingEnvironment, setEditingEnvironment] =
    useState<CustomerEnvironment | null>(null)
  const [environmentForm, setEnvironmentForm] =
    useState<EnvironmentForm>(EMPTY_ENVIRONMENT)

  const updateCustomer = useMutation({
    mutationFn: async (payload: CustomerForm) => {
      await api.patch(
        `/organizations/${orgId}/customers/${customerId}/`,
        {
          name: payload.name,
          external_id: payload.external_id || null,
          notes: payload.notes,
        },
      )
    },
    onSuccess: async () => {
      setEditingCustomer(false)
      await invalidate()
    },
  })

  const saveEnvironment = useMutation({
    mutationFn: async (form: EnvironmentForm) => {
      const payload = {
        product: form.product,
        release: form.release,
        subscription_plan: form.subscription_plan || null,
        deployment_type: form.deployment_type || null,
        name: form.name,
        is_primary: form.is_primary,
        notes: form.notes,
      }
      if (editingEnvironment) {
        await api.patch(
          `/organizations/${orgId}/customers/${customerId}/environments/${editingEnvironment.id}/`,
          payload,
        )
      } else {
        await api.post(
          `/organizations/${orgId}/customers/${customerId}/environments/`,
          payload,
        )
      }
    },
    onSuccess: async () => {
      setEnvironmentOpen(false)
      setEditingEnvironment(null)
      setEnvironmentForm(EMPTY_ENVIRONMENT)
      await queryClient.invalidateQueries({
        queryKey: ['org', orgId, 'customers', customerId, 'environments'],
      })
    },
  })

  const setPrimary = useMutation({
    mutationFn: async (environmentId: string) => {
      await api.patch(
        `/organizations/${orgId}/customers/${customerId}/environments/${environmentId}/`,
        { is_primary: true },
      )
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: ['org', orgId, 'customers', customerId, 'environments'],
      })
    },
  })

  const deleteEnvironment = useMutation({
    mutationFn: async (environmentId: string) => {
      await api.delete(
        `/organizations/${orgId}/customers/${customerId}/environments/${environmentId}/`,
      )
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: ['org', orgId, 'customers', customerId, 'environments'],
      })
    },
  })

  if (
    isLoading ||
    customer.isLoading ||
    environments.isLoading ||
    catalog.isLoading ||
    plans.isLoading ||
    deployments.isLoading
  ) {
    return <LoadingPage />
  }

  if (!organization || !customer.data) {
    return (
      <EmptyState
        title="Customer not found"
        description="This customer does not exist in the selected workspace."
        action={<Link to={`/orgs/${orgId}/customers`}>Back to customers</Link>}
      />
    )
  }

  const customerValue = customer.data
  const canWrite = can('support_agent')
  const releaseOptions = catalog.releases
    .filter((release) => release.product === environmentForm.product)
    .map((release) => ({
      value: release.id,
      label: `${release.version} (order ${release.release_order})`,
    }))

  function openEditCustomer() {
    setCustomerForm({
      name: customerValue.name,
      external_id: customerValue.external_id ?? '',
      notes: customerValue.notes,
    })
    setEditingCustomer(true)
  }

  function openCreateEnvironment() {
    setEditingEnvironment(null)
    setEnvironmentForm(EMPTY_ENVIRONMENT)
    setEnvironmentOpen(true)
  }

  function openEditEnvironment(environment: CustomerEnvironment) {
    setEditingEnvironment(environment)
    setEnvironmentForm({
      product: environment.product,
      release: environment.release,
      subscription_plan: environment.subscription_plan ?? '',
      deployment_type: environment.deployment_type ?? '',
      name: environment.name,
      is_primary: environment.is_primary,
      notes: environment.notes,
    })
    setEnvironmentOpen(true)
  }

  function submitCustomer(event: FormEvent) {
    event.preventDefault()
    updateCustomer.mutate(customerForm)
  }

  function submitEnvironment(event: FormEvent) {
    event.preventDefault()
    saveEnvironment.mutate(environmentForm)
  }

  return (
    <div className="page">
      <PageHeader
        eyebrow={
          <>
            <Link to={`/orgs/${orgId}/customers`}>Customers</Link> /
            environments
          </>
        }
        title={customerValue.name}
        description={
          customerValue.external_id
            ? `External ID ${customerValue.external_id}`
            : 'No external reference.'
        }
        actions={
          canWrite ? (
            <>
              <Button variant="secondary" onClick={openEditCustomer}>
                Edit customer
              </Button>
              <Button onClick={openCreateEnvironment}>
                Add environment
              </Button>
            </>
          ) : null
        }
      />

      {updateCustomer.isError ? (
        <ErrorBanner message={errorMessage(updateCustomer.error)} />
      ) : null}
      {deleteEnvironment.isError ? (
        <ErrorBanner message={errorMessage(deleteEnvironment.error)} />
      ) : null}

      <Card>
        <div className="card-header">
          <h2>Environments</h2>
          <span className="mono quiet">
            {environments.data?.length ?? 0} configured
          </span>
        </div>
        {(environments.data ?? []).length === 0 ? (
          <p className="quiet">
            No environments yet. Add one to pin this customer to a product,
            release, plan and deployment type.
          </p>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Product / release</th>
                  <th scope="col">Plan</th>
                  <th scope="col">Deployment</th>
                  <th scope="col">Primary</th>
                  <th scope="col">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {(environments.data ?? []).map((environment) => {
                  const release = catalog.releases.find(
                    (row) => row.id === environment.release,
                  )
                  const product = catalog.products.find(
                    (row) => row.id === environment.product,
                  )
                  const plan = plans.data?.find(
                    (row) => row.id === environment.subscription_plan,
                  )
                  const deployment = deployments.data?.find(
                    (row) => row.id === environment.deployment_type,
                  )
                  return (
                    <tr key={environment.id}>
                      <td>
                        <strong>{environment.name}</strong>
                        {environment.notes ? (
                          <p className="quiet table-note">
                            {environment.notes}
                          </p>
                        ) : null}
                      </td>
                      <td>
                        {product?.name ?? '—'}{' '}
                        <span className="mono">/ {release?.version ?? '—'}</span>
                      </td>
                      <td>{plan?.name ?? '—'}</td>
                      <td>{deployment?.name ?? '—'}</td>
                      <td>
                        {environment.is_primary ? (
                          <Badge tone="accent">Primary</Badge>
                        ) : canWrite ? (
                          <Button
                            variant="ghost"
                            onClick={() => setPrimary.mutate(environment.id)}
                            disabled={setPrimary.isPending}
                          >
                            Set primary
                          </Button>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="table-actions">
                        {canWrite ? (
                          <>
                            <Button
                              variant="ghost"
                              onClick={() => openEditEnvironment(environment)}
                            >
                              Edit
                            </Button>
                            <Button
                              variant="ghost"
                              onClick={() => {
                                if (
                                  window.confirm(
                                    `Delete environment ${environment.name}?`,
                                  )
                                ) {
                                  deleteEnvironment.mutate(environment.id)
                                }
                              }}
                            >
                              Delete
                            </Button>
                          </>
                        ) : null}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <DialogShell
        open={editingCustomer}
        onClose={() => setEditingCustomer(false)}
        title="Edit customer"
      >
        {updateCustomer.isError ? (
          <ErrorBanner message={errorMessage(updateCustomer.error)} />
        ) : null}
        <form onSubmit={submitCustomer} className="stack">
          <TextInput
            label="Name"
            value={customerForm.name}
            onChange={(event) =>
              setCustomerForm({ ...customerForm, name: event.target.value })
            }
            error={fieldError(updateCustomer.error, 'name')}
            maxLength={120}
            required
          />
          <TextInput
            label="External ID"
            value={customerForm.external_id}
            onChange={(event) =>
              setCustomerForm({
                ...customerForm,
                external_id: event.target.value,
              })
            }
            error={fieldError(updateCustomer.error, 'external_id')}
            maxLength={100}
          />
          <TextArea
            label="Notes"
            value={customerForm.notes}
            onChange={(event) =>
              setCustomerForm({ ...customerForm, notes: event.target.value })
            }
            rows={3}
          />
          <FormActions>
            <Button variant="ghost" onClick={() => setEditingCustomer(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={updateCustomer.isPending}>
              {updateCustomer.isPending ? 'Saving…' : 'Save changes'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>

      <DialogShell
        open={environmentOpen}
        onClose={() => setEnvironmentOpen(false)}
        title={editingEnvironment ? 'Edit environment' : 'Add environment'}
        description="The release must belong to the selected product. Only one environment can be primary."
      >
        {saveEnvironment.isError ? (
          <ErrorBanner message={errorMessage(saveEnvironment.error)} />
        ) : null}
        <form onSubmit={submitEnvironment} className="stack">
          <div className="form-grid">
            <Select
              label="Product"
              value={environmentForm.product}
              onChange={(event) =>
                setEnvironmentForm({
                  ...environmentForm,
                  product: event.target.value,
                  release: '',
                })
              }
              error={fieldError(saveEnvironment.error, 'product')}
              options={catalog.products.map((product) => ({
                value: product.id,
                label: product.name,
              }))}
              placeholder="Select a product"
              required
            />
            <Select
              label="Release"
              value={environmentForm.release}
              onChange={(event) =>
                setEnvironmentForm({
                  ...environmentForm,
                  release: event.target.value,
                })
              }
              error={fieldError(saveEnvironment.error, 'release')}
              options={releaseOptions}
              placeholder={
                environmentForm.product
                  ? 'Select a release'
                  : 'Select a product first'
              }
              disabled={!environmentForm.product}
              required
            />
          </div>
          <div className="form-grid">
            <Select
              label="Subscription plan"
              value={environmentForm.subscription_plan}
              onChange={(event) =>
                setEnvironmentForm({
                  ...environmentForm,
                  subscription_plan: event.target.value,
                })
              }
              options={(plans.data ?? []).map((plan) => ({
                value: plan.id,
                label: plan.name,
              }))}
              placeholder="None"
            />
            <Select
              label="Deployment type"
              value={environmentForm.deployment_type}
              onChange={(event) =>
                setEnvironmentForm({
                  ...environmentForm,
                  deployment_type: event.target.value,
                })
              }
              options={(deployments.data ?? []).map((deployment) => ({
                value: deployment.id,
                label: deployment.name,
              }))}
              placeholder="None"
            />
          </div>
          <TextInput
            label="Environment name"
            value={environmentForm.name}
            onChange={(event) =>
              setEnvironmentForm({
                ...environmentForm,
                name: event.target.value,
              })
            }
            error={fieldError(saveEnvironment.error, 'name')}
            placeholder="Production"
            maxLength={60}
            required
          />
          <TextArea
            label="Notes"
            value={environmentForm.notes}
            onChange={(event) =>
              setEnvironmentForm({
                ...environmentForm,
                notes: event.target.value,
              })
            }
            rows={2}
          />
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={environmentForm.is_primary}
              onChange={(event) =>
                setEnvironmentForm({
                  ...environmentForm,
                  is_primary: event.target.checked,
                })
              }
            />
            Primary environment
          </label>
          <FormActions>
            <Button variant="ghost" onClick={() => setEnvironmentOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={saveEnvironment.isPending}>
              {saveEnvironment.isPending
                ? 'Saving…'
                : editingEnvironment
                  ? 'Save environment'
                  : 'Add environment'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>
    </div>
  )
}
