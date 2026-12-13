'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { getApiAuthToken, getStoredToken } from '@/lib/supabase'
import { checkFounderAccess, type FounderAccess } from '@/lib/founderAccess'

/**
 * Founder sign-in.
 *
 * There is no founder password. Access is the signed-in account's admin
 * status, checked by the backend (GET /api/v1/me/admin) and enforced again
 * by every admin API route. This page only routes: admins go on into the
 * app (as the old page did), everyone else is told why not.
 */
export default function FounderLoginPage() {
  const router = useRouter()
  const [access, setAccess] = useState<FounderAccess | 'checking'>('checking')

  const check = useCallback(async () => {
    setAccess('checking')
    const token = (await getApiAuthToken()) || getStoredToken()
    const result = await checkFounderAccess(token)
    setAccess(result)
    if (result === 'admin') router.replace('/')
  }, [router])

  useEffect(() => {
    void check()
  }, [check])

  return (
    <div className="min-h-screen bg-gray-900 flex flex-col items-center justify-center px-4">
      <div className="w-full max-w-md">
        <div className="bg-white/10 rounded-2xl border border-white/20 p-8 shadow-2xl">
          <div className="text-center mb-6">
            <h1 className="text-2xl font-bold text-white">Founder Access</h1>
            <p className="text-gray-300 text-sm mt-2">
              Sign in with your BinaApp admin account.
            </p>
          </div>

          {(access === 'checking' || access === 'admin') && (
            <p className="text-center text-gray-300 text-sm" role="status">
              {access === 'admin' ? 'Access confirmed. Opening BinaApp…' : 'Checking your account…'}
            </p>
          )}

          {access === 'signed_out' && (
            <a
              href="/login?redirect=/founder-login"
              className="block w-full text-center px-6 py-3 bg-white text-gray-900 font-semibold rounded-lg hover:bg-gray-100 focus:outline-none focus:ring-2 focus:ring-white focus:ring-offset-2 focus:ring-offset-gray-900 transition-colors"
            >
              Log in
            </a>
          )}

          {access === 'not_admin' && (
            <div className="space-y-4">
              <p className="bg-red-500/20 border border-red-400/30 rounded-lg px-4 py-3 text-red-200 text-sm" role="alert">
                This account does not have founder access.
              </p>
              <a
                href="/my-projects"
                className="block w-full text-center px-6 py-3 bg-white/10 text-white font-semibold rounded-lg hover:bg-white/20 transition-colors"
              >
                Back to my projects
              </a>
            </div>
          )}

          {access === 'error' && (
            <div className="space-y-4">
              <p className="bg-red-500/20 border border-red-400/30 rounded-lg px-4 py-3 text-red-200 text-sm" role="alert">
                Could not check your account. Try again.
              </p>
              <button
                type="button"
                onClick={() => void check()}
                className="w-full px-6 py-3 bg-white text-gray-900 font-semibold rounded-lg hover:bg-gray-100 transition-colors"
              >
                Try again
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
