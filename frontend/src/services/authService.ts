import { apiClient } from './apiClient'
import type { LoginPayload, RegisterPayload, TokenResponse, User } from '../types/auth'

export const authService = {
  login(payload: LoginPayload): Promise<TokenResponse> {
    return apiClient.post<TokenResponse>('/auth/login', payload, { skipAuth: true })
  },

  register(payload: RegisterPayload): Promise<User> {
    return apiClient.post<User>('/auth/register', payload, { skipAuth: true })
  },

  refresh(refreshToken: string): Promise<TokenResponse> {
    return apiClient.post<TokenResponse>(
      '/auth/refresh',
      { refresh_token: refreshToken },
      { skipAuth: true },
    )
  },

  logout(refreshToken: string): Promise<void> {
    return apiClient.post<void>(
      '/auth/logout',
      { refresh_token: refreshToken },
      { skipAuth: true },
    )
  },

  getCurrentUser(): Promise<User> {
    return apiClient.get<User>('/users/me')
  },
}
