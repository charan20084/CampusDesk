import { apiClient } from './apiClient'
import type {
  Ticket,
  TicketAssignmentHistoryItem,
  TicketMessage,
  TicketStatus,
  TicketStatusHistoryItem,
} from '../types/ticket'

export const ticketService = {
  listTickets(status?: TicketStatus): Promise<Ticket[]> {
    const query = status ? `?ticket_status=${encodeURIComponent(status)}` : ''
    return apiClient.get<Ticket[]>(`/tickets${query}`)
  },

  getTicket(ticketId: string): Promise<Ticket> {
    return apiClient.get<Ticket>(`/tickets/${ticketId}`)
  },

  claimTicket(ticketId: string): Promise<Ticket> {
    return apiClient.post<Ticket>(`/tickets/${ticketId}/claim`, {})
  },

  unclaimTicket(ticketId: string, reason: string): Promise<Ticket> {
    return apiClient.post<Ticket>(`/tickets/${ticketId}/unclaim`, { reason })
  },

  updateStatus(ticketId: string, status: TicketStatus, reason?: string): Promise<Ticket> {
    return apiClient.patch<Ticket>(`/tickets/${ticketId}/status`, {
      status,
      reason: reason?.trim() || null,
    })
  },

  listMessages(ticketId: string): Promise<TicketMessage[]> {
    return apiClient.get<TicketMessage[]>(`/tickets/${ticketId}/messages`)
  },

  addMessage(
    ticketId: string,
    body: string,
    isInternalNote: boolean,
  ): Promise<TicketMessage> {
    return apiClient.post<TicketMessage>(`/tickets/${ticketId}/messages`, {
      body,
      is_internal_note: isInternalNote,
    })
  },

  getStatusHistory(ticketId: string): Promise<TicketStatusHistoryItem[]> {
    return apiClient.get<TicketStatusHistoryItem[]>(`/tickets/${ticketId}/history/status`)
  },

  getAssignmentHistory(ticketId: string): Promise<TicketAssignmentHistoryItem[]> {
    return apiClient.get<TicketAssignmentHistoryItem[]>(
      `/tickets/${ticketId}/history/assignments`,
    )
  },
}
