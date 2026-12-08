'use client'

import React, { createContext, useContext, useEffect, useState, useMemo, useCallback } from 'react'
import type { UserRole } from './types'
import { logout as apiLogout } from './api/config'

export interface CurrentUserSession {
  username: string
  role: UserRole
  userId: string
  token: string | null
  isAuthenticated: boolean
  isLoaded: boolean
  isAdmin: boolean
  isOperator: boolean
  isViewer: boolean
  canEdit: boolean
  canAdmin: boolean
  logout: () => Promise<void>
  refreshSession: () => void
}

const AuthContext = createContext<CurrentUserSession | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null)
  const [username, setUsername] = useState<string>('admin')
  const [role, setRole] = useState<UserRole>('admin')
  const [userId, setUserId] = useState<string>('')
  const [isLoaded, setIsLoaded] = useState(false)

  const syncFromStorage = useCallback(() => {
    if (typeof window === 'undefined') return
    const storedToken = localStorage.getItem('sentinel_token')
    const storedUser = localStorage.getItem('sentinel_username') || ''
    // Unknown or missing role = least privilege. (The server enforces roles; this only drives the UI.)
    const storedRole = (localStorage.getItem('sentinel_role') as UserRole) || 'viewer'
    const storedId = localStorage.getItem('sentinel_user_id') || ''

    setToken(storedToken)
    setUsername(storedUser)
    setRole(['admin', 'operator', 'viewer'].includes(storedRole) ? storedRole : 'viewer')
    setUserId(storedId)
    setIsLoaded(true)
  }, [])

  useEffect(() => {
    syncFromStorage()
    const handleStorage = (e: StorageEvent) => {
      if (e.key?.startsWith('sentinel_')) {
        syncFromStorage()
      }
    }
    window.addEventListener('storage', handleStorage)
    return () => window.removeEventListener('storage', handleStorage)
  }, [syncFromStorage])

  const handleLogout = useCallback(async () => {
    // Revoke on the server first (it needs the token), then clear every local copy.
    await apiLogout()
    setToken(null)
  }, [])

  const value = useMemo<CurrentUserSession>(() => {
    const isAuthenticated = Boolean(token)
    const isAdmin = role === 'admin'
    const isOperator = role === 'operator'
    const isViewer = role === 'viewer'
    const canEdit = isAdmin || isOperator
    const canAdmin = isAdmin

    return {
      username,
      role,
      userId,
      token,
      isAuthenticated,
      isLoaded,
      isAdmin,
      isOperator,
      isViewer,
      canEdit,
      canAdmin,
      logout: handleLogout,
      refreshSession: syncFromStorage,
    }
  }, [token, username, role, userId, isLoaded, handleLogout, syncFromStorage])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useCurrentUser(): CurrentUserSession {
  const ctx = useContext(AuthContext)
  if (!ctx) {
    // Graceful fallback for components rendered outside AuthProvider (e.g. tests or isolated SSR)
    return {
      username: 'guest',
      role: 'viewer',
      userId: 'guest',
      token: null,
      isAuthenticated: false,
      isLoaded: true,
      isAdmin: false,
      isOperator: false,
      isViewer: true,
      canEdit: false,
      canAdmin: false,
      logout: async () => {},
      refreshSession: () => {},
    }
  }
  return ctx
}
