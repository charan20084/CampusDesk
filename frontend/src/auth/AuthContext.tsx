import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { authService } from '../services/authService'
import { setAuthFailureHandler } from '../services/apiClient'
import { tokenStorage } from './tokenStorage'
import type { LoginPayload, RegisterPayload, User } from '../types/auth'

interface AuthContextValue {
  user: User | null
  isAuthenticated: boolean
  isLoading: boolean
  login: (payload: LoginPayload) => Promise<User>
  register: (payload: RegisterPayload) => Promise<User>
  logout: () => Promise<void>
  refreshUser: () => Promise<User | null>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [isLoading, setIsLoading] = useState(true)

  const clearSession = useCallback(() => {
    tokenStorage.clear()
    setUser(null)
  }, [])

  useEffect(() => {
    setAuthFailureHandler(() => {
      setUser(null)
    })
    return () => setAuthFailureHandler(null)
  }, [])

  const refreshUser = useCallback(async (): Promise<User | null> => {
    const accessToken = tokenStorage.getAccessToken()
    const refreshToken = tokenStorage.getRefreshToken()
    if (!accessToken && !refreshToken) {
      setUser(null)
      return null
    }
    try {
      const me = await authService.getCurrentUser()
      setUser(me)
      return me
    } catch {
      clearSession()
      return null
    }
  }, [clearSession])

  useEffect(() => {
    let active = true
    void (async () => {
      await refreshUser()
      if (active) setIsLoading(false)
    })()
    return () => {
      active = false
    }
  }, [refreshUser])

  const login = useCallback(async (payload: LoginPayload): Promise<User> => {
    const tokens = await authService.login(payload)
    tokenStorage.saveTokens(tokens)
    const me = await authService.getCurrentUser()
    setUser(me)
    return me
  }, [])

  const register = useCallback(async (payload: RegisterPayload): Promise<User> => {
    return authService.register(payload)
  }, [])

  const logout = useCallback(async (): Promise<void> => {
    const refreshToken = tokenStorage.getRefreshToken()
    try {
      if (refreshToken) {
        await authService.logout(refreshToken)
      }
    } catch {
      // Clear local session even if token was already revoked/expired server-side
    } finally {
      clearSession()
    }
  }, [clearSession])

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isAuthenticated: Boolean(user),
      isLoading,
      login,
      register,
      logout,
      refreshUser,
    }),
    [user, isLoading, login, register, logout, refreshUser],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider')
  }
  return ctx
}
