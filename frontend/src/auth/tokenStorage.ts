import type { TokenResponse } from '../types/auth'

const ACCESS_TOKEN_KEY = 'campusdesk.access_token'
const REFRESH_TOKEN_KEY = 'campusdesk.refresh_token'
const EXPIRES_AT_KEY = 'campusdesk.token_expires_at'

export const tokenStorage = {
  getAccessToken(): string | null {
    return window.localStorage.getItem(ACCESS_TOKEN_KEY)
  },

  getRefreshToken(): string | null {
    return window.localStorage.getItem(REFRESH_TOKEN_KEY)
  },

  getExpiresAt(): number | null {
    const raw = window.localStorage.getItem(EXPIRES_AT_KEY)
    if (!raw) return null
    const parsed = Number(raw)
    return Number.isFinite(parsed) ? parsed : null
  },

  isAccessTokenExpired(bufferSeconds = 10): boolean {
    const expiresAt = this.getExpiresAt()
    if (!expiresAt) return false
    return Date.now() >= expiresAt - bufferSeconds * 1000
  },

  saveTokens(tokens: TokenResponse): void {
    window.localStorage.setItem(ACCESS_TOKEN_KEY, tokens.access_token)
    window.localStorage.setItem(REFRESH_TOKEN_KEY, tokens.refresh_token)
    const expiresAt = Date.now() + tokens.expires_in * 1000
    window.localStorage.setItem(EXPIRES_AT_KEY, String(expiresAt))
  },

  clear(): void {
    window.localStorage.removeItem(ACCESS_TOKEN_KEY)
    window.localStorage.removeItem(REFRESH_TOKEN_KEY)
    window.localStorage.removeItem(EXPIRES_AT_KEY)
  },
}
