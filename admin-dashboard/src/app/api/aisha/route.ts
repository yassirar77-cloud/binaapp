import { NextRequest, NextResponse } from 'next/server'
import { supabaseAdmin } from '@/lib/supabase-admin'

import { requireFounder } from '@/lib/require-founder'
import { AISHA_PAYMENT_FIELDS, AISHA_SUB_FIELDS, summarizeAisha } from '@/lib/aisha'

export const dynamic = 'force-dynamic'

/** Everyone who signed up for Aisha Voice Order, and what each has paid. */
export async function GET(request: NextRequest) {
  const denied = await requireFounder(request)
  if (denied) return denied
  try {
    const [subs, payments] = await Promise.all([
      supabaseAdmin.from('aisha_subscriptions').select(AISHA_SUB_FIELDS)
        .order('created_at', { ascending: false }).limit(2000),
      supabaseAdmin.from('aisha_payments').select(AISHA_PAYMENT_FIELDS).eq('status', 'paid').limit(10000),
    ])
    if (subs.error) throw subs.error
    if (payments.error) throw payments.error
    return NextResponse.json(summarizeAisha((subs.data ?? []) as any, (payments.data ?? []) as any))
  } catch (error) {
    console.error('[Aisha] API error:', error)
    return NextResponse.json({ error: 'Failed to fetch Aisha customers' }, { status: 500 })
  }
}
