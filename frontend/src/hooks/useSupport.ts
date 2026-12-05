import { useCallback } from 'react'
import {
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { api, fetchAllPages } from '../lib/api'
import type {
  CaseMessage,
  CaseStatus,
  DraftType,
  SupportCase,
  SupportDraft,
} from '../types'

function orgPath(orgId: string, path: string): string {
  return `/organizations/${orgId}/${path}`
}

function orgQueryKey(orgId: string, ...parts: string[]) {
  return ['org', orgId, ...parts]
}

export function useCases(
  orgId: string,
  filters: { status?: CaseStatus | ''; search?: string; mine?: boolean } = {},
) {
  return useQuery({
    queryKey: orgQueryKey(
      orgId,
      'cases',
      filters.status ?? '',
      filters.search ?? '',
      filters.mine ? 'mine' : '',
    ),
    queryFn: () =>
      fetchAllPages<SupportCase>(orgPath(orgId, 'cases/'), {
        status: filters.status || undefined,
        search: filters.search || undefined,
        mine: filters.mine ? '1' : undefined,
      }),
  })
}

export function useCase(orgId: string, caseId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'cases', caseId),
    queryFn: async () => {
      const { data } = await api.get<SupportCase>(
        orgPath(orgId, `cases/${caseId}/`),
      )
      return data
    },
  })
}

export function useCreateCase(orgId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: {
      title: string
      customer_account: string
      customer_environment?: string
      external_ticket_id?: string
    }) => {
      const { data } = await api.post<SupportCase>(
        orgPath(orgId, 'cases/'),
        payload,
      )
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: orgQueryKey(orgId, 'cases'),
      })
    },
  })
}

export function useUpdateCase(orgId: string, caseId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: Partial<SupportCase>) => {
      const { data } = await api.patch<SupportCase>(
        orgPath(orgId, `cases/${caseId}/`),
        payload,
      )
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: orgQueryKey(orgId, 'cases'),
      })
    },
  })
}

export function useCaseMessages(orgId: string, caseId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'cases', caseId, 'messages'),
    queryFn: () =>
      fetchAllPages<CaseMessage>(
        orgPath(orgId, `cases/${caseId}/messages/`),
      ),
  })
}

export function useAddCaseMessage(orgId: string, caseId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: {
      content: string
      is_customer_visible: boolean
    }) => {
      const { data } = await api.post<CaseMessage>(
        orgPath(orgId, `cases/${caseId}/messages/`),
        payload,
      )
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: orgQueryKey(orgId, 'cases', caseId),
      })
    },
  })
}

export function useDrafts(orgId: string, caseId: string) {
  return useQuery({
    queryKey: orgQueryKey(orgId, 'cases', caseId, 'drafts'),
    queryFn: () =>
      fetchAllPages<SupportDraft>(
        orgPath(orgId, `cases/${caseId}/drafts/`),
      ),
  })
}

export function useGenerateDraft(orgId: string, caseId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: {
      draft_type: DraftType
      question?: string
      release?: string
      idempotencyKey: string
    }) => {
      const { data } = await api.post<SupportDraft>(
        orgPath(orgId, `cases/${caseId}/drafts/`),
        {
          draft_type: payload.draft_type,
          question: payload.question || undefined,
          release: payload.release || undefined,
        },
        { headers: { 'Idempotency-Key': payload.idempotencyKey } },
      )
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: orgQueryKey(orgId, 'cases', caseId),
      })
    },
  })
}

export function useUpdateDraft(orgId: string, caseId: string, draftId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (content: string) => {
      const { data } = await api.patch<SupportDraft>(
        orgPath(orgId, `cases/${caseId}/drafts/${draftId}/`),
        { content },
      )
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: orgQueryKey(orgId, 'cases', caseId),
      })
    },
  })
}

export function useDraftFeedback(
  orgId: string,
  caseId: string,
  draftId: string,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: {
      feedback_type: string
      comment: string
    }) => {
      const { data } = await api.post(
        orgPath(
          orgId,
          `cases/${caseId}/drafts/${draftId}/feedback/`,
        ),
        payload,
      )
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: orgQueryKey(orgId, 'cases', caseId),
      })
    },
  })
}

export function useSaveDraftAsAnswer(orgId: string, caseId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: {
      draft: string
      title: string
      question_pattern?: string
    }) => {
      const { data } = await api.post(
        orgPath(orgId, 'saved-answers/'),
        payload,
      )
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: orgQueryKey(orgId, 'cases', caseId),
      })
    },
  })
}

export function useSaveDraftAsMacro(orgId: string, caseId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: {
      draft: string
      shortcode: string
      title: string
    }) => {
      const { data } = await api.post(orgPath(orgId, 'macros/'), payload)
      return data
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: orgQueryKey(orgId, 'cases', caseId),
      })
    },
  })
}

export function useCopyToClipboard() {
  return useCallback(async (text: string) => {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return
    }
    const area = document.createElement('textarea')
    area.value = text
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    document.execCommand('copy')
    document.body.removeChild(area)
  }, [])
}
