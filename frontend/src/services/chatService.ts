import { apiClient } from './apiClient'
import type {
  CategorySummary,
  ChatMessage,
  ConfirmTicketDraftPayload,
  Conversation,
  DepartmentSummary,
  MessageQueuedResponse,
  TicketDraft,
} from '../types/chat'

export const chatService = {
  listConversations(): Promise<Conversation[]> {
    return apiClient.get<Conversation[]>('/conversations')
  },

  createConversation(title?: string | null): Promise<Conversation> {
    return apiClient.post<Conversation>('/conversations', { title: title ?? null })
  },

  listMessages(conversationId: string): Promise<ChatMessage[]> {
    return apiClient.get<ChatMessage[]>(`/conversations/${conversationId}/messages`)
  },

  sendMessage(conversationId: string, content: string): Promise<MessageQueuedResponse> {
    return apiClient.post<MessageQueuedResponse>(`/conversations/${conversationId}/messages`, {
      content,
    })
  },

  listDrafts(conversationId: string): Promise<TicketDraft[]> {
    return apiClient.get<TicketDraft[]>(`/conversations/${conversationId}/drafts`)
  },

  confirmDraft(
    conversationId: string,
    draftId: string,
    payload: ConfirmTicketDraftPayload = {},
  ): Promise<TicketDraft> {
    return apiClient.post<TicketDraft>(
      `/conversations/${conversationId}/drafts/${draftId}/confirm`,
      payload,
    )
  },

  dismissDraft(conversationId: string, draftId: string): Promise<TicketDraft> {
    return apiClient.post<TicketDraft>(
      `/conversations/${conversationId}/drafts/${draftId}/dismiss`,
      {},
    )
  },

  listDepartments(): Promise<DepartmentSummary[]> {
    return apiClient.get<DepartmentSummary[]>('/departments')
  },

  listCategories(): Promise<CategorySummary[]> {
    return apiClient.get<CategorySummary[]>('/categories')
  },
}
