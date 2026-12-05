import { useCallback, useEffect } from 'react'
import { useMutation, useQuery, useQueryClient, useQueries } from '@tanstack/react-query'
import { api, fetchAllPages } from '../lib/api'
import type {
  CustomerAccount,
  CustomerEnvironment,
  CustomerRestriction,
  DeploymentType,
  DocumentRevision,
  DocumentStatus,
  KnowledgeDocument,
  KnowledgeSearchResponse,
  Product,
  Release,
  ReleaseRule,
  SubscriptionPlan,
} from '../types'

function orgPath(orgId: string, path: string): string {
  return `/organizations/${orgId}/${path}`
}

function orgQueryKey(orgId: string, ...parts: string[]) {
  return ['org', orgId, ...parts]
}

export function useOrgInvalidate(orgId: string) {
  const queryClient = useQueryClient()
  return useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['org', orgId] }),
    [queryClient, orgId],
  )
}

export function useProducts(orgId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'products'),
    queryFn: () => fetchAllPages<Product>(orgPath(orgId, 'products/')),
  })
}

export function useProduct(orgId: string, productId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'products', productId),
    queryFn: async () => {
      const { data } = await api.get<Product>(
        orgPath(orgId, `products/${productId}/`),
      )
      return data
    },
  })
}

export function useReleases(orgId: string, productId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'releases', productId),
    queryFn: () =>
      fetchAllPages<Release>(
        orgPath(orgId, `products/${productId}/releases/`),
      ),
  })
}

export function useAllReleases(orgId: string) {
  const products = useProducts(orgId)
  const queries = useQueries({
    queries: (products.data ?? []).map((product) => ({
      queryKey: orgQueryKey(orgId, 'releases', product.id),
      queryFn: () =>
        fetchAllPages<Release>(
          orgPath(orgId, `products/${product.id}/releases/`),
        ),
    })),
  })
  const releases = queries.flatMap((query) => query.data ?? [])
  return {
    products: products.data ?? [],
    releases,
    isLoading:
      products.isLoading || queries.some((query) => query.isLoading),
  }
}

export function usePlans(orgId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'plans'),
    queryFn: () =>
      fetchAllPages<SubscriptionPlan>(orgPath(orgId, 'subscription-plans/')),
  })
}

export function useDeploymentTypes(orgId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'deployments'),
    queryFn: () =>
      fetchAllPages<DeploymentType>(orgPath(orgId, 'deployment-types/')),
  })
}

export function useCustomers(orgId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'customers'),
    queryFn: () =>
      fetchAllPages<CustomerAccount>(orgPath(orgId, 'customers/')),
  })
}

export function useCustomer(orgId: string, customerId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'customers', customerId),
    queryFn: async () => {
      const { data } = await api.get<CustomerAccount>(
        orgPath(orgId, `customers/${customerId}/`),
      )
      return data
    },
  })
}

export function useEnvironments(orgId: string, customerId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'customers', customerId, 'environments'),
    queryFn: () =>
      fetchAllPages<CustomerEnvironment>(
        orgPath(orgId, `customers/${customerId}/environments/`),
      ),
  })
}

export interface DocumentFilters {
  search?: string
  approval_status?: string
}

export function useDocuments(orgId: string, filters: DocumentFilters) {
  const params = new URLSearchParams()
  if (filters.search) {
    params.set('search', filters.search)
  }
  if (filters.approval_status) {
    params.set('approval_status', filters.approval_status)
  }
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return useQuery({
    queryKey: orgQueryKey(orgId, 'documents', suffix),
    queryFn: () =>
      fetchAllPages<KnowledgeDocument>(
        orgPath(orgId, `knowledge/${suffix}`),
      ),
    refetchInterval: (current) => {
      const rows = current.state.data ?? []
      const busy = rows.some(
        (row) =>
          row.processing_status === 'pending' ||
          row.processing_status === 'processing',
      )
      return busy ? 3000 : false
    },
  })
}

export function useDocument(orgId: string, documentId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'documents', documentId),
    queryFn: async () => {
      const { data } = await api.get<KnowledgeDocument>(
        orgPath(orgId, `knowledge/${documentId}/`),
      )
      return data
    },
  })
}

export function useDocumentRevisions(orgId: string, documentId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'documents', documentId, 'revisions'),
    queryFn: () =>
      fetchAllPages<DocumentRevision>(
        orgPath(orgId, `knowledge/${documentId}/revisions/`),
      ),
  })
}

export function useReleaseRules(orgId: string, documentId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'documents', documentId, 'releases'),
    queryFn: () =>
      fetchAllPages<ReleaseRule>(
        orgPath(orgId, `knowledge/${documentId}/releases/`),
      ),
  })
}

export function useDocumentRestrictions(orgId: string, documentId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'documents', documentId, 'customers'),
    queryFn: () =>
      fetchAllPages<CustomerRestriction>(
        orgPath(orgId, `knowledge/${documentId}/customers/`),
      ),
  })
}

export function useDeleteDocument(orgId: string, documentId: string) {
  const invalidate = useOrgInvalidate(orgId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      await api.delete(orgPath(orgId, `knowledge/${documentId}/`))
    },
    onSuccess: async () => {
      queryClient.removeQueries({
        queryKey: orgQueryKey(orgId, 'documents', documentId),
      })
      await invalidate()
    },
  })
}

/** Poll ingestion progress while a document is queued or processing. */
export function useDocumentStatus(
  orgId: string,
  documentId: string,
  enabled: boolean,
) {
  const invalidate = useOrgInvalidate(orgId)
  const query = useQuery({
    queryKey: orgQueryKey(orgId, 'documents', documentId, 'status'),
    queryFn: async () => {
      const { data } = await api.get<DocumentStatus>(
        orgPath(orgId, `knowledge/${documentId}/status/`),
      )
      return data
    },
    enabled,
    refetchInterval: (current) => {
      const state = current.state.data?.processing_status
      return state === 'pending' || state === 'processing' ? 2000 : false
    },
  })
  const settled =
    query.data?.processing_status === 'ready' ||
    query.data?.processing_status === 'failed'
  useEffect(() => {
    if (settled) {
      // Refresh the document and revision rows once processing settles.
      void invalidate()
    }
  }, [settled, invalidate])
  return query
}

export interface UploadDocumentInput {
  file: File
  title?: string
  classification?: 'internal_only' | 'customer_visible'
}

export function useUploadDocument(orgId: string) {
  const invalidate = useOrgInvalidate(orgId)
  return useMutation({
    mutationFn: async (input: UploadDocumentInput) => {
      const body = new FormData()
      body.append('file', input.file)
      if (input.title) {
        body.append('title', input.title)
      }
      if (input.classification) {
        body.append('classification', input.classification)
      }
      const { data } = await api.post<KnowledgeDocument>(
        orgPath(orgId, 'knowledge/upload/'),
        body,
      )
      return data
    },
    onSuccess: async () => {
      await invalidate()
    },
  })
}

export function useUploadRevision(orgId: string, documentId: string) {
  const invalidate = useOrgInvalidate(orgId)
  return useMutation({
    mutationFn: async (file: File) => {
      const body = new FormData()
      body.append('file', file)
      const { data } = await api.post<KnowledgeDocument>(
        orgPath(orgId, `knowledge/${documentId}/upload/`),
        body,
      )
      return data
    },
    onSuccess: async () => {
      await invalidate()
    },
  })
}

export function useReprocessDocument(orgId: string, documentId: string) {
  const invalidate = useOrgInvalidate(orgId)
  return useMutation({
    mutationFn: async () => {
      const { data } = await api.post<KnowledgeDocument>(
        orgPath(orgId, `knowledge/${documentId}/reprocess/`),
      )
      return data
    },
    onSuccess: async () => {
      await invalidate()
    },
  })
}

export interface KnowledgeSearchInput {
  query: string
  release?: string
  customer?: string
  audience?: 'team' | 'customer'
  limit?: number
}

export function useKnowledgeSearch(orgId: string) {
  return useMutation({
    mutationFn: async (input: KnowledgeSearchInput) => {
      const { data } = await api.get<KnowledgeSearchResponse>(
        orgPath(orgId, 'knowledge/search/'),
        {
          params: {
            q: input.query,
            release: input.release || undefined,
            customer: input.customer || undefined,
            audience: input.audience ?? 'team',
            limit: input.limit ?? 10,
          },
        },
      )
      return data
    },
  })
}
