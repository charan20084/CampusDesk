export type TicketStatus =
  | 'OPEN'
  | 'ASSIGNED'
  | 'IN_PROGRESS'
  | 'WAITING_FOR_REQUESTER'
  | 'RESOLVED'
  | 'CLOSED'

export type TicketPriority = 'LOW' | 'MEDIUM' | 'HIGH' | 'URGENT'

export type SensitivityLevel = 'STANDARD' | 'CONFIDENTIAL'

export interface Ticket {
  id: string
  ticket_number: string
  title: string
  description: string
  status: TicketStatus
  priority: TicketPriority
  category_id: string
  department_id: string
  requester_id: string
  created_by: string
  assigned_staff_id: string | null
  source_conversation_id: string | null
  is_sensitive: boolean
  sensitivity_level: SensitivityLevel
  version: number
  created_at: string
  updated_at: string
  resolved_at: string | null
  closed_at: string | null
}

export interface TicketMessage {
  id: string
  ticket_id: string
  sender_id: string
  sender_role: string
  body: string
  is_internal_note: boolean
  created_at: string
}

export interface TicketStatusHistoryItem {
  id: string
  ticket_id: string
  from_status: string | null
  to_status: string
  changed_by: string
  reason: string | null
  created_at: string
}

export interface TicketAssignmentHistoryItem {
  id: string
  ticket_id: string
  previous_staff_id: string | null
  new_staff_id: string | null
  assigned_by: string
  action: string
  created_at: string
}
