import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  useProduct,
  useProducts,
  useReleases,
  useOrgInvalidate,
} from '../hooks/useCatalog'
import { useOrg } from '../hooks/useSession'
import { api, errorMessage, fieldError } from '../lib/api'
import { formatDate } from '../lib/format'
import type { Release } from '../types'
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
  TextArea,
  TextInput,
} from '../components/ui'

interface ProductForm {
  name: string
  description: string
  is_active: boolean
}

const EMPTY_PRODUCT: ProductForm = {
  name: '',
  description: '',
  is_active: true,
}

export function ProductsPage() {
  const { orgId = '' } = useParams()
  const { organization, can, isLoading } = useOrg(orgId)
  const products = useProducts(orgId)
  const invalidate = useOrgInvalidate(orgId)
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState<ProductForm>(EMPTY_PRODUCT)

  const createProduct = useMutation({
    mutationFn: async (payload: ProductForm) => {
      const { data } = await api.post(
        `/organizations/${orgId}/products/`,
        payload,
      )
      return data
    },
    onSuccess: async () => {
      setOpen(false)
      setForm(EMPTY_PRODUCT)
      await invalidate()
    },
  })

  if (isLoading || products.isLoading) {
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
    createProduct.mutate(form)
  }

  return (
    <div className="page">
      <PageHeader
        eyebrow={organization.name}
        title="Products & releases"
        description="Releases are ordered explicitly, never by version text. Knowledge is scoped to these releases."
        actions={
          can('knowledge_manager') ? (
            <Button onClick={() => setOpen(true)}>New product</Button>
          ) : null
        }
      />

      {products.isError ? (
        <ErrorBanner message={errorMessage(products.error)} />
      ) : null}

      {(products.data ?? []).length === 0 ? (
        <EmptyState
          title="No products yet"
          description="Add the first product and its ordered releases so knowledge and customer environments can reference them."
          action={
            can('knowledge_manager') ? (
              <Button onClick={() => setOpen(true)}>Create product</Button>
            ) : undefined
          }
        />
      ) : (
        <div className="card-grid">
          {(products.data ?? []).map((product) => (
            <Card key={product.id} className="product-card">
              <div className="card-header">
                <div>
                  <h2>{product.name}</h2>
                  <p className="mono quiet">{product.slug}</p>
                </div>
                <Badge tone={product.is_active ? 'success' : 'neutral'}>
                  {product.is_active ? 'Active' : 'Inactive'}
                </Badge>
              </div>
              <p className="card-body">
                {product.description || 'No description.'}
              </p>
              <Link
                className="btn btn-secondary"
                to={`/orgs/${orgId}/products/${product.id}`}
              >
                Releases
              </Link>
            </Card>
          ))}
        </div>
      )}

      <DialogShell
        open={open}
        onClose={() => setOpen(false)}
        title="New product"
        description="The slug is generated from the name and must be unique in this workspace."
      >
        {createProduct.isError ? (
          <ErrorBanner message={errorMessage(createProduct.error)} />
        ) : null}
        <form onSubmit={submit} className="stack">
          <TextInput
            label="Name"
            value={form.name}
            onChange={(event) =>
              setForm({ ...form, name: event.target.value })
            }
            error={fieldError(createProduct.error, 'name')}
            maxLength={120}
            required
          />
          <TextArea
            label="Description"
            value={form.description}
            onChange={(event) =>
              setForm({ ...form, description: event.target.value })
            }
            rows={3}
          />
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={form.is_active}
              onChange={(event) =>
                setForm({ ...form, is_active: event.target.checked })
              }
            />
            Active
          </label>
          <FormActions>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={createProduct.isPending}>
              {createProduct.isPending ? 'Creating…' : 'Create product'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>
    </div>
  )
}

interface ReleaseForm {
  version: string
  release_order: string
  release_date: string
  end_of_support_date: string
  is_active: boolean
}

const EMPTY_RELEASE: ReleaseForm = {
  version: '',
  release_order: '',
  release_date: '',
  end_of_support_date: '',
  is_active: true,
}

function releaseToForm(release: Release): ReleaseForm {
  return {
    version: release.version,
    release_order: String(release.release_order),
    release_date: release.release_date ?? '',
    end_of_support_date: release.end_of_support_date ?? '',
    is_active: release.is_active,
  }
}

function releasePayload(form: ReleaseForm) {
  return {
    version: form.version,
    release_order: Number(form.release_order),
    release_date: form.release_date || null,
    end_of_support_date: form.end_of_support_date || null,
    is_active: form.is_active,
  }
}

export function ProductDetailPage() {
  const { orgId = '', productId = '' } = useParams()
  const { organization, can, isLoading } = useOrg(orgId)
  const product = useProduct(orgId, productId)
  const releases = useReleases(orgId, productId)
  const invalidate = useOrgInvalidate(orgId)
  const queryClient = useQueryClient()
  const [editingProduct, setEditingProduct] = useState(false)
  const [productForm, setProductForm] = useState<ProductForm>(EMPTY_PRODUCT)
  const [releaseOpen, setReleaseOpen] = useState(false)
  const [editingRelease, setEditingRelease] = useState<Release | null>(null)
  const [releaseForm, setReleaseForm] = useState<ReleaseForm>(EMPTY_RELEASE)

  const updateProduct = useMutation({
    mutationFn: async (payload: ProductForm) => {
      await api.patch(
        `/organizations/${orgId}/products/${productId}/`,
        payload,
      )
    },
    onSuccess: async () => {
      setEditingProduct(false)
      await invalidate()
    },
  })

  const saveRelease = useMutation({
    mutationFn: async (payload: ReturnType<typeof releasePayload>) => {
      if (editingRelease) {
        await api.patch(
          `/organizations/${orgId}/products/${productId}/releases/${editingRelease.id}/`,
          payload,
        )
      } else {
        await api.post(
          `/organizations/${orgId}/products/${productId}/releases/`,
          payload,
        )
      }
    },
    onSuccess: async () => {
      setReleaseOpen(false)
      setEditingRelease(null)
      setReleaseForm(EMPTY_RELEASE)
      await queryClient.invalidateQueries({
        queryKey: ['org', orgId, 'releases', productId],
      })
    },
  })

  const deleteRelease = useMutation({
    mutationFn: async (releaseId: string) => {
      await api.delete(
        `/organizations/${orgId}/products/${productId}/releases/${releaseId}/`,
      )
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: ['org', orgId, 'releases', productId],
      })
    },
  })

  if (isLoading || product.isLoading || releases.isLoading) {
    return <LoadingPage />
  }

  if (!organization || !product.data) {
    return (
      <EmptyState
        title="Product not found"
        description="This product does not exist in the selected workspace."
        action={<Link to={`/orgs/${orgId}/products`}>Back to products</Link>}
      />
    )
  }

  const productValue = product.data
  const canWrite = can('knowledge_manager')

  function openEditProduct() {
    setProductForm({
      name: productValue.name,
      description: productValue.description,
      is_active: productValue.is_active,
    })
    setEditingProduct(true)
  }

  function openCreateRelease() {
    setEditingRelease(null)
    setReleaseForm(EMPTY_RELEASE)
    setReleaseOpen(true)
  }

  function openEditRelease(release: Release) {
    setEditingRelease(release)
    setReleaseForm(releaseToForm(release))
    setReleaseOpen(true)
  }

  function submitProduct(event: FormEvent) {
    event.preventDefault()
    updateProduct.mutate(productForm)
  }

  function submitRelease(event: FormEvent) {
    event.preventDefault()
    saveRelease.mutate(releasePayload(releaseForm))
  }

  return (
    <div className="page">
      <PageHeader
        eyebrow={
          <>
            <Link to={`/orgs/${orgId}/products`}>Products</Link> / release
            catalog
          </>
        }
        title={productValue.name}
        description={productValue.description || 'No description.'}
        actions={
          canWrite ? (
            <>
              <Button variant="secondary" onClick={openEditProduct}>
                Edit product
              </Button>
              <Button onClick={openCreateRelease}>Add release</Button>
            </>
          ) : null
        }
      />

      {updateProduct.isError ? (
        <ErrorBanner message={errorMessage(updateProduct.error)} />
      ) : null}
      {deleteRelease.isError ? (
        <ErrorBanner message={errorMessage(deleteRelease.error)} />
      ) : null}

      <Card>
        <div className="card-header">
          <h2>Releases</h2>
          <span className="mono quiet">
            {releases.data?.length ?? 0} ordered
          </span>
        </div>
        {(releases.data ?? []).length === 0 ? (
          <p className="quiet">
            No releases yet. Release-specific knowledge cannot be scoped until
            a release exists.
          </p>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Order</th>
                  <th scope="col">Version</th>
                  <th scope="col">Released</th>
                  <th scope="col">End of support</th>
                  <th scope="col">Status</th>
                  <th scope="col">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {(releases.data ?? []).map((release) => (
                  <tr key={release.id}>
                    <td className="mono">{release.release_order}</td>
                    <td>
                      <strong>{release.version}</strong>
                    </td>
                    <td>{formatDate(release.release_date)}</td>
                    <td>{formatDate(release.end_of_support_date)}</td>
                    <td>
                      <Badge tone={release.is_active ? 'success' : 'neutral'}>
                        {release.is_active ? 'Active' : 'Inactive'}
                      </Badge>
                    </td>
                    <td className="table-actions">
                      {canWrite ? (
                        <>
                          <Button
                            variant="ghost"
                            onClick={() => openEditRelease(release)}
                          >
                            Edit
                          </Button>
                          <Button
                            variant="ghost"
                            onClick={() => {
                              if (
                                window.confirm(
                                  `Delete release ${release.version}? This cannot be undone.`,
                                )
                              ) {
                                deleteRelease.mutate(release.id)
                              }
                            }}
                          >
                            Delete
                          </Button>
                        </>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <DialogShell
        open={editingProduct}
        onClose={() => setEditingProduct(false)}
        title="Edit product"
      >
        {updateProduct.isError ? (
          <ErrorBanner message={errorMessage(updateProduct.error)} />
        ) : null}
        <form onSubmit={submitProduct} className="stack">
          <TextInput
            label="Name"
            value={productForm.name}
            onChange={(event) =>
              setProductForm({ ...productForm, name: event.target.value })
            }
            error={fieldError(updateProduct.error, 'name')}
            maxLength={120}
            required
          />
          <TextArea
            label="Description"
            value={productForm.description}
            onChange={(event) =>
              setProductForm({
                ...productForm,
                description: event.target.value,
              })
            }
            rows={3}
          />
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={productForm.is_active}
              onChange={(event) =>
                setProductForm({
                  ...productForm,
                  is_active: event.target.checked,
                })
              }
            />
            Active
          </label>
          <FormActions>
            <Button variant="ghost" onClick={() => setEditingProduct(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={updateProduct.isPending}>
              {updateProduct.isPending ? 'Saving…' : 'Save changes'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>

      <DialogShell
        open={releaseOpen}
        onClose={() => setReleaseOpen(false)}
        title={editingRelease ? 'Edit release' : 'Add release'}
        description="Release order is an explicit integer used for interval eligibility."
      >
        {saveRelease.isError ? (
          <ErrorBanner message={errorMessage(saveRelease.error)} />
        ) : null}
        <form onSubmit={submitRelease} className="stack">
          <div className="form-grid">
            <TextInput
              label="Version"
              value={releaseForm.version}
              onChange={(event) =>
                setReleaseForm({
                  ...releaseForm,
                  version: event.target.value,
                })
              }
              error={fieldError(saveRelease.error, 'version')}
              maxLength={50}
              required
            />
            <TextInput
              label="Release order"
              type="number"
              min={1}
              value={releaseForm.release_order}
              onChange={(event) =>
                setReleaseForm({
                  ...releaseForm,
                  release_order: event.target.value,
                })
              }
              error={fieldError(saveRelease.error, 'release_order')}
              required
            />
          </div>
          <div className="form-grid">
            <TextInput
              label="Release date"
              type="date"
              value={releaseForm.release_date}
              onChange={(event) =>
                setReleaseForm({
                  ...releaseForm,
                  release_date: event.target.value,
                })
              }
              error={fieldError(saveRelease.error, 'release_date')}
            />
            <TextInput
              label="End of support"
              type="date"
              value={releaseForm.end_of_support_date}
              onChange={(event) =>
                setReleaseForm({
                  ...releaseForm,
                  end_of_support_date: event.target.value,
                })
              }
              error={fieldError(saveRelease.error, 'end_of_support_date')}
            />
          </div>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={releaseForm.is_active}
              onChange={(event) =>
                setReleaseForm({
                  ...releaseForm,
                  is_active: event.target.checked,
                })
              }
            />
            Active
          </label>
          <FormActions>
            <Button variant="ghost" onClick={() => setReleaseOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={saveRelease.isPending}>
              {saveRelease.isPending
                ? 'Saving…'
                : editingRelease
                  ? 'Save release'
                  : 'Add release'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>
    </div>
  )
}
