export type ConversationStatus =
  | 'ACTIVE'
  | 'AWAITING_CLARIFICATION'
  | 'ESCALATED_TO_TICKET'
  | 'ARCHIVED'

export type MessageSenderType = 'USER' | 'ASSISTANT' | 'SYSTEM'

export type ProcessingStatus = 'PENDING' | 'PROCESSING' | 'COMPLETED' | 'FAILED'

export type TicketDraftStatus = 'PENDING_CONFIRMATION' | 'CONFIRMED' | 'DISMISSED'

export type TicketPriority = 'LOW' | 'MEDIUM' | 'HIGH' | 'URGENT'

export interface Conversation {
  id: string
  user_id: string
  title: string | null
  status: ConversationStatus
  created_at: string
  updated_at: string
}

export interface SourceReference {
  chunk_id?: string | null
  document_id?: string
  title?: string | null
  chunk_index?: number | null
  source_uri?: string | null
  version?: number | null
  similarity_score?: number | null
  excerpt?: string | null
}

export interface ChatMessage {
  id: string
  conversation_id: string
  sender_type: MessageSenderType
  content: string
  processing_status: ProcessingStatus
  parent_message_id: string | null
  source_references: SourceReference[] | null
  error_message: string | null
  created_at: string
}

export interface MessageQueuedResponse {
  conversation_id: string
  message_id: string
  processing_status: ProcessingStatus
}

export interface TicketDraft {
  id: string
  conversation_id: string
  source_message_id: string
  user_id: string
  proposed_title: string
  proposed_description: string
  recommended_category_id: string | null
  recommended_department_id: string | null
  is_sensitive: boolean
  status: TicketDraftStatus
  confirmed_ticket_id: string | null
  created_at: string
}

export interface ConfirmTicketDraftPayload {
  title?: string | null
  description?: string | null
  category_id?: string | null
  priority?: TicketPriority | null
}

export interface DepartmentSummary {
  id: string
  name: string
  code: string
  is_active: boolean
}

export interface CategorySummary {
  id: string
  department_id: string
  name: string
  code: string
  default_priority: TicketPriority
  requires_confidential_handling: boolean
  is_active: boolean
}
