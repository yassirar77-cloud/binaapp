import { NextResponse } from 'next/server'
import { supabaseAdmin } from '@/lib/supabase-admin'
import { PAID_ADDON_STATUSES, PAID_PAYMENT_STATUSES } from '@/lib/revenue'

import { requireFounder } from '@/lib/require-founder'
import { mytDay, mytStartOfDay } from '@/lib/myt'

export const dynamic = 'force-dynamic'

export async function GET(request: Request) {
  const denied = await requireFounder(request)
  if (denied) return denied
  try {
    // 30 Malaysia days, today included, each from its own midnight.
    const DAY_MS = 24 * 60 * 60 * 1000
    const todayStart = new Date(mytStartOfDay()).getTime()
    const since = new Date(todayStart - 29 * DAY_MS).toISOString()

    const [usersRes, paymentsRes, addonRes] = await Promise.all([
      supabaseAdmin.from('profiles').select('created_at')
        .gte('created_at', since)
        .order('created_at', { ascending: true }),
      // Use payments table instead of transactions
      supabaseAdmin.from('payments').select('amount, created_at')
        .in('status', PAID_PAYMENT_STATUSES)
        .gte('created_at', since)
        .order('created_at', { ascending: true }),
      // Also include addon_purchases for complete revenue picture
      supabaseAdmin.from('addon_purchases').select('total_price, created_at')
        .in('status', PAID_ADDON_STATUSES)
        .gte('created_at', since)
        .order('created_at', { ascending: true }),
    ])

    // Log query results for debugging
    console.log('[Charts] profiles rows:', usersRes.data?.length, 'error:', usersRes.error?.message)
    console.log('[Charts] payments rows:', paymentsRes.data?.length, 'error:', paymentsRes.error?.message)
    console.log('[Charts] addon_purchases rows:', addonRes.data?.length, 'error:', addonRes.error?.message)

    // Group users by day
    const usersByDay: Record<string, number> = {}
    for (const u of usersRes.data ?? []) {
      const day = mytDay(u.created_at)
      usersByDay[day] = (usersByDay[day] || 0) + 1
    }

    // Group revenue by day (combine payments + addon_purchases)
    const revenueByDay: Record<string, number> = {}
    for (const t of paymentsRes.data ?? []) {
      const day = mytDay(t.created_at)
      revenueByDay[day] = (revenueByDay[day] || 0) + (Number(t.amount) || 0)
    }
    for (const t of addonRes.data ?? []) {
      const day = mytDay(t.created_at)
      revenueByDay[day] = (revenueByDay[day] || 0) + (Number(t.total_price) || 0)
    }

    // Generate full 30 day range
    const days: string[] = []
    for (let i = 29; i >= 0; i--) {
      days.push(mytDay(new Date(todayStart - i * DAY_MS)))
    }

    const signupChart = days.map(day => ({
      date: day,
      label: new Date(day).toLocaleDateString('en-MY', { day: 'numeric', month: 'short', timeZone: 'UTC' }),
      count: usersByDay[day] || 0,
    }))

    const revenueChart = days.map(day => ({
      date: day,
      label: new Date(day).toLocaleDateString('en-MY', { day: 'numeric', month: 'short', timeZone: 'UTC' }),
      amount: revenueByDay[day] || 0,
    }))

    return NextResponse.json({ signupChart, revenueChart })
  } catch (error) {
    console.error('[Charts] API error:', error)
    return NextResponse.json({ error: 'Failed to fetch chart data' }, { status: 500 })
  }
}
