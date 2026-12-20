export type StaffAvailability = 'AVAILABLE' | 'BUSY' | 'OFFLINE'

export interface DepartmentDetail {
  id: string
  code: string
  name: string
  description: string | null
  is_confidential_handler: boolean
  is_active: boolean
  created_at: string
}

export interface StaffProfile {
  id: string
  user_id: string
  department_id: string
  availability_status: StaffAvailability
  can_handle_sensitive: boolean
  updated_at: string
}
