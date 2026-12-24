import { createClient } from '@supabase/supabase-js'
import { getAttribution } from './attribution'
import { resilientAuthLock } from './authLock'

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL
const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY

// Backend API URL for auth operations
const API_BASE =
  process.env.NEXT_PUBLIC_API_URL ||
  'https://binaapp-backend.onrender.com'

// Token storage key
const TOKEN_KEY = 'binaapp_auth_token'
const USER_KEY = 'binaapp_user'
const TOKEN_EXPIRY_KEY = 'binaapp_token_expiry'

// Token refresh threshold (5 minutes before expiry)
const TOKEN_REFRESH_THRESHOLD_MS = 5 * 60 * 1000

// Singleton promise to prevent concurrent refresh requests
let refreshPromise: Promise<string | null> | null = null

export const supabase =
  supabaseUrl && supabaseAnonKey
    ? createClient(supabaseUrl, supabaseAnonKey, {
        auth: {
          autoRefreshToken: true,
          persistSession: true,
          detectSessionInUrl: true,
          storage: typeof window !== 'undefined' ? window.localStorage : undefined,
          // Mobile browser support
          flowType: 'pkce', // Better for mobile browsers
          // Every database call waits for this lock. The library's default
          // fails the call after 10s when another (frozen) tab holds it —
          // see lib/authLock.ts.
          lock: resilientAuthLock,
          debug: process.env.NODE_ENV === 'development',
        },
        global: {
          headers: {
            'X-Client-Info': 'binaapp-web',
          },
        },
      })
    : null

/**
 * Get stored auth token from localStorage
 */
export function getStoredToken(): string | null {
  if (typeof window === 'undefined') return null
  const token = localStorage.getItem(TOKEN_KEY)

  // DEBUG: Log token retrieval
  if (token) {
    console.log('[Auth] 🔍 Retrieved token from localStorage:', token.substring(0, 20) + '...')
    console.log('[Auth] 🔍 Token length:', token.length)

    // Check for invalid token values
    if (token === 'undefined' || token === 'null' || token === 'None' || token === '') {
      console.error('[Auth] ❌ Invalid token stored in localStorage:', token)
      // Clear the invalid token
      localStorage.removeItem(TOKEN_KEY)
      return null
    }
  } else {
    console.log('[Auth] ⚠️ No token found in localStorage')
  }

  return token
}


/** Readable text from an API error body. FastAPI sends validation failures
 *  as a list in `detail`, which used to reach the user as "[object Object]". */
export function apiErrorMessage(data: any, fallback: string): string {
  const detail = data?.detail
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0]
    const field = Array.isArray(first?.loc) ? String(first.loc[first.loc.length - 1]) : ''
    if (field === 'email') return 'Alamat e-mel tidak sah. Sila semak dan cuba lagi.'
    if (field === 'password') return 'Kata laluan tidak sah. Sila gunakan sekurang-kurangnya 8 aksara.'
    const msg = typeof first?.msg === 'string' ? first.msg.replace(/^Value error, /, '') : ''
    if (msg) return msg
  }
  if (detail && typeof detail === 'object' && typeof detail.message === 'string') return detail.message
  return data?.error || data?.message || fallback
}

/**
 * Get an auth token usable for backend API calls.
 *
 * Priority:
 * 1) Custom backend JWT stored in localStorage (`binaapp_auth_token`)
 * 2) Supabase session access token (OAuth / magic link)
 */
export async function getApiAuthToken(): Promise<string | null> {
  // Refresh first: the token lasts a day, and a returning user whose token
  // had lapsed was told to log in again at generate / publish / pay even
  // though the page still showed them as signed in.
  const customToken = (await ensureValidToken()) || getStoredToken()
  if (customToken) return customToken

  if (typeof window === 'undefined' || !supabase) return null

  try {
    const {
      data: { session },
    } = await supabase.auth.getSession()
    return session?.access_token || null
  } catch {
    return null
  }
}

/**
 * Store auth token in localStorage AND as a cookie (for middleware)
 */
function storeAuthData(token: string, user: any) {
  if (typeof window === 'undefined') return

  // DEBUG: Validate token before storing
  if (!token || token === 'undefined' || token === 'null' || token === 'None') {
    console.error('[Auth] ❌ Attempted to store invalid token:', token)
    return
  }

  console.log('[Auth] ✅ Storing token:', token.substring(0, 20) + '...')
  console.log('[Auth] ✅ Token length:', token.length)

  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(USER_KEY, JSON.stringify(user))

  // Also set as cookie so middleware can check auth status
  // Cookie expires in 7 days, matches typical JWT expiration
  const expires = new Date(Date.now() + 7 * 24 * 60 * 60 * 1000).toUTCString()
  document.cookie = `${TOKEN_KEY}=${token}; path=/; expires=${expires}; SameSite=Lax`
}

/**
 * Clear stored auth data (localStorage and cookie)
 */
export function clearAuthData() {
  if (typeof window === 'undefined') return
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
  localStorage.removeItem(TOKEN_EXPIRY_KEY)

  // Also clear the cookie
  document.cookie = `${TOKEN_KEY}=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT`
}

/**
 * Decode JWT token to extract payload (without verification)
 * Used client-side to check expiration time
 */
function decodeToken(token: string): { exp?: number; sub?: string; email?: string } | null {
  try {
    const base64Url = token.split('.')[1]
    if (!base64Url) return null

    const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/')
    const jsonPayload = decodeURIComponent(
      atob(base64)
        .split('')
        .map((c) => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2))
        .join('')
    )
    return JSON.parse(jsonPayload)
  } catch (e) {
    console.error('[Auth] Failed to decode token:', e)
    return null
  }
}

/**
 * Check if the stored token is expiring soon (within 5 minutes)
 */
export function isTokenExpiringSoon(): boolean {
  if (typeof window === 'undefined') return false

  const token = getStoredToken()
  if (!token) return false

  const payload = decodeToken(token)
  if (!payload?.exp) return false

  const expiresAt = payload.exp * 1000 // Convert to milliseconds
  const now = Date.now()

  return (expiresAt - now) < TOKEN_REFRESH_THRESHOLD_MS
}

/**
 * Check if the stored token has expired
 */
export function isTokenExpired(): boolean {
  if (typeof window === 'undefined') return true

  const token = getStoredToken()
  if (!token) return true

  const payload = decodeToken(token)
  if (!payload?.exp) return true

  const expiresAt = payload.exp * 1000 // Convert to milliseconds
  return Date.now() >= expiresAt
}

/**
 * Get token expiration time in milliseconds
 */
export function getTokenExpiryTime(): number | null {
  if (typeof window === 'undefined') return null

  const token = getStoredToken()
  if (!token) return null

  const payload = decodeToken(token)
  if (!payload?.exp) return null

  return payload.exp * 1000 // Convert to milliseconds
}

/**
 * Refresh the authentication token via backend API
 * Uses singleton pattern to prevent concurrent refresh requests
 */
export async function refreshToken(): Promise<string | null> {
  if (typeof window === 'undefined') return null

  // If there's already a refresh in progress, return that promise
  if (refreshPromise) {
    console.log('[Auth] Token refresh already in progress, waiting...')
    return refreshPromise
  }

  const currentToken = getStoredToken()
  if (!currentToken) {
    console.log('[Auth] No token to refresh')
    return null
  }

  console.log('[Auth] Starting token refresh...')

  refreshPromise = (async () => {
    try {
      const response = await fetch(`${API_BASE}/api/v1/refresh`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${currentToken}`
        }
      })

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}))
        console.error('[Auth] Token refresh failed:', response.status, errorData)

        // If refresh fails with 401, the token is truly invalid
        if (response.status === 401) {
          clearAuthData()
          return null
        }
        return null
      }

      const data = await response.json()

      if (data.access_token) {
        // Store the new token
        const storedUser = localStorage.getItem(USER_KEY)
        const user = storedUser ? JSON.parse(storedUser) : data.user
        storeAuthData(data.access_token, user)
        console.log('[Auth] Token refreshed successfully')
        return data.access_token
      }

      return null
    } catch (error) {
      console.error('[Auth] Token refresh error:', error)
      return null
    } finally {
      refreshPromise = null
    }
  })()

  return refreshPromise
}

/**
 * Ensure token is valid, refreshing if necessary
 * Returns the valid token or null if authentication failed
 */
export async function ensureValidToken(): Promise<string | null> {
  if (typeof window === 'undefined') return null

  const token = getStoredToken()
  if (!token) return null

  // If token is expired, try to refresh
  if (isTokenExpired()) {
    console.log('[Auth] Token expired, attempting refresh...')
    return await refreshToken()
  }

  // If token is expiring soon, refresh proactively
  if (isTokenExpiringSoon()) {
    console.log('[Auth] Token expiring soon, refreshing proactively...')
    // Fire and forget - return current token but refresh in background
    refreshToken().catch(console.error)
    return token
  }

  return token
}

// Backup keys for session preservation during external redirects
const AUTH_TOKEN_BACKUP_KEY = 'binaapp_auth_token_backup'
const USER_BACKUP_KEY = 'binaapp_user_backup'

/**
 * Backup auth state to sessionStorage before external redirect (e.g., payment gateway)
 * This helps preserve the session if localStorage is cleared during redirect
 */
export function backupAuthState(): void {
  if (typeof window === 'undefined') return

  try {
    const token = localStorage.getItem(TOKEN_KEY)
    const user = localStorage.getItem(USER_KEY)

    if (token) {
      sessionStorage.setItem(AUTH_TOKEN_BACKUP_KEY, token)
      console.log('[Auth] Backed up token to sessionStorage')
    }
    if (user) {
      sessionStorage.setItem(USER_BACKUP_KEY, user)
      console.log('[Auth] Backed up user to sessionStorage')
    }
  } catch (error) {
    console.error('[Auth] Failed to backup auth state:', error)
  }
}

/**
 * Restore auth state from sessionStorage backup
 * Used after returning from external redirect if localStorage was cleared
 */
export function restoreAuthState(): boolean {
  if (typeof window === 'undefined') return false

  try {
    const backupToken = sessionStorage.getItem(AUTH_TOKEN_BACKUP_KEY)
    const backupUser = sessionStorage.getItem(USER_BACKUP_KEY)

    if (backupToken) {
      localStorage.setItem(TOKEN_KEY, backupToken)
      console.log('[Auth] Restored token from sessionStorage backup')

      if (backupUser) {
        localStorage.setItem(USER_KEY, backupUser)
      }

      // Clear backups after restore
      sessionStorage.removeItem(AUTH_TOKEN_BACKUP_KEY)
      sessionStorage.removeItem(USER_BACKUP_KEY)

      return true
    }

    return false
  } catch (error) {
    console.error('[Auth] Failed to restore auth state:', error)
    return false
  }
}

/**
 * Register a new user via backend API
 */
export async function signUp(
  email: string,
  password: string,
  fullName: string,
  referralCode?: string | null
) {
  // The stored first touch, plus the referral code from the signup link —
  // sent explicitly so it is not lost when storage is blocked.
  const stored = getAttribution()
  const attribution = referralCode ? { ...(stored || {}), ref: referralCode } : stored

  const response = await fetch(`${API_BASE}/api/v1/register`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      email,
      password,
      full_name: fullName,
      // How this visitor first reached binaapp.my (null when unknown).
      attribution,
    }),
  })

  const data = await response.json()

  if (!response.ok) {
    throw new Error(apiErrorMessage(data, 'Gagal mendaftar akaun'))
  }

  // Store the token and user data
  storeAuthData(data.access_token, data.user)

  return data
}

/**
 * Sign in a user via backend API.
 *
 * NOTE: this issues a custom backend JWT (signed with JWT_SECRET_KEY, not
 * the Supabase JWT secret) and stores it in localStorage. It does NOT
 * call `supabase.auth.setSession()`, so the supabase-js client stays on
 * the anon role for the lifetime of the session: `auth.uid()` is NULL
 * and any client read of an RLS-protected table whose policy depends on
 * `auth.uid() = user_id` will return 0 rows.
 *
 * Practical consequence: do NOT gate UI on `supabase.from(<rls table>)`
 * reads — they will look like "no row" even when the row exists. Route
 * those checks through the backend API (service role) instead. The
 * "Had Tercapai (60/0)" PRO-user bug was caused by exactly this pattern
 * reading the `subscriptions` table; see lib/quota.ts.
 *
 * Fixing this for real means either setting a Supabase session at login
 * (issue Supabase-signed JWTs) or migrating every RLS-protected client
 * read to a backend endpoint. Out of scope for this diff.
 */
export async function signIn(email: string, password: string) {
  const response = await fetch(`${API_BASE}/api/v1/login`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      email,
      password,
    }),
  })

  const data = await response.json()

  if (!response.ok) {
    throw new Error(apiErrorMessage(data, 'Gagal log masuk'))
  }

  // Store the token and user data
  storeAuthData(data.access_token, data.user)

  return data
}

/**
 * Verify the current user's email with the 6-digit code.
 * Requires a stored auth token (set at signup/login).
 */
export async function verifyEmail(code: string) {
  const token = getStoredToken()
  if (!token) {
    throw new Error('Sila log masuk semula untuk mengesahkan e-mel anda.')
  }

  const response = await fetch(`${API_BASE}/api/v1/verify-email`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ code }),
  })

  const data = await response.json()

  if (!response.ok) {
    throw new Error(apiErrorMessage(data, 'Kod pengesahan tidak sah'))
  }

  // Keep stored user in sync so UI can unlock publish/pay without re-login.
  try {
    const storedUser = localStorage.getItem(USER_KEY)
    if (storedUser) {
      const user = JSON.parse(storedUser)
      user.email_verified = true
      localStorage.setItem(USER_KEY, JSON.stringify(user))
    }
  } catch {
    // non-fatal
  }

  return data
}

/**
 * Correct a mistyped signup email (unverified accounts only). The backend
 * moves the account to the new address, emails a fresh code there and
 * returns a new token carrying the new address.
 */
export async function changeEmail(newEmail: string) {
  const token = getStoredToken()
  if (!token) {
    throw new Error('Sila log masuk semula untuk menukar e-mel anda.')
  }

  const response = await fetch(`${API_BASE}/api/v1/change-email`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ email: newEmail }),
  })

  const data = await response.json()

  if (!response.ok) {
    throw new Error(apiErrorMessage(data, 'Gagal menukar e-mel'))
  }

  let user: any = { email: data.email, email_verified: false }
  try {
    const storedUser = localStorage.getItem(USER_KEY)
    if (storedUser) user = { ...JSON.parse(storedUser), email: data.email }
  } catch {
    // non-fatal
  }
  storeAuthData(data.access_token, user)

  return data
}

/**
 * Request a new verification code to be emailed to the current user.
 */
export async function resendVerification() {
  const token = getStoredToken()
  if (!token) {
    throw new Error('Sila log masuk semula untuk menghantar kod baharu.')
  }

  const response = await fetch(`${API_BASE}/api/v1/resend-verification`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
    },
  })

  const data = await response.json()

  if (!response.ok) {
    throw new Error(apiErrorMessage(data, 'Gagal menghantar kod pengesahan'))
  }

  return data
}

/**
 * Sign out user - clear stored tokens
 */
export async function signOut() {
  // Clear our stored token
  clearAuthData()

  // Also clear Supabase session if available
  if (supabase) {
    try {
      await supabase.auth.signOut()
    } catch (e) {
      // Ignore errors - we've already cleared local storage
    }
  }
}

/**
 * Get current user from stored data or Supabase session
 */
export async function getCurrentUser() {
  // First check localStorage
  if (typeof window !== 'undefined') {
    const storedUser = localStorage.getItem(USER_KEY)
    if (storedUser) {
      try {
        return JSON.parse(storedUser)
      } catch (e) {
        // Invalid JSON, clear it
        localStorage.removeItem(USER_KEY)
      }
    }
  }

  // Fallback to Supabase session
  if (!supabase) return null
  const { data: { user } } = await supabase.auth.getUser()
  return user
}
