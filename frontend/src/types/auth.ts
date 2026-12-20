export type UserRole = 'STUDENT' | 'FACULTY' | 'STAFF' | 'ADMIN'

export interface User {
  id: string
  email: string
  university_id: string | null
  full_name: string
  role: UserRole
  is_active: boolean
  created_at: string
}

export interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
}

export interface LoginPayload {
  email: string
  password: string
}

export interface RegisterPayload {
  email: string
  full_name: string
  password: string
  university_id?: string | null
  role?: UserRole
}

export interface ApiErrorShape {
  status: number
  code: string
  message: string
}
