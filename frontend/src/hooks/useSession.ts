import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ensureCsrf, fetchAllPages } from '../lib/api'
import type { MeResponse, Organization, Role } from '../types'

export const ROLE_RANK: Record<Role, number> = {
  support_agent: 10,
  knowledge_manager: 20,
  administrator: 30,
  owner: 40,
}

export const ROLE_LABEL: Record<Role, string> = {
  support_agent: 'Support agent',
  knowledge_manager: 'Knowledge manager',
  administrator: 'Administrator',
  owner: 'Owner',
}

export function useMe() {
  return useQuery<MeResponse>({
    queryKey: ['me'],
    queryFn: async () => {
      const { data } = await api.get<MeResponse>('/auth/me/')
      return data
    },
    retry: false,
    staleTime: 5 * 60 * 1000,
  })
}

export function useOrganizations() {
  return useQuery<Organization[]>({
    queryKey: ['organizations'],
    queryFn: () => fetchAllPages<Organization>('/organizations/'),
    retry: false,
    staleTime: 5 * 60 * 1000,
  })
}

export function useLogin() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (values: { email: string; password: string }) => {
      await ensureCsrf()
      const { data } = await api.post('/auth/session/login/', values)
      return data
    },
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['me'] }),
        queryClient.invalidateQueries({ queryKey: ['organizations'] }),
      ])
    },
  })
}

export function useLogout() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      await ensureCsrf()
      await api.post('/auth/session/logout/')
    },
    onSuccess: () => {
      queryClient.clear()
    },
  })
}

export function useCreateOrganization() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (name: string) => {
      const { data } = await api.post<Organization>('/organizations/', {
        name,
      })
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['organizations'] })
    },
  })
}

export function canRole(role: Role | null, minimum: Role): boolean {
  if (!role) {
    return false
  }
  return ROLE_RANK[role] >= ROLE_RANK[minimum]
}

export function useOrg(orgId: string | undefined) {
  const organizations = useOrganizations()
  const organization =
    organizations.data?.find((row) => row.id === orgId) ?? null
  const role = organization?.role ?? null
  return {
    organizations: organizations.data ?? [],
    organization,
    role,
    can: (minimum: Role) => canRole(role, minimum),
    isLoading: organizations.isLoading,
    isError: organizations.isError,
  }
}
