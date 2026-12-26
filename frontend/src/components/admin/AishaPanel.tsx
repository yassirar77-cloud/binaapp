'use client'

/**
 * Admin → Aisha: every restaurant that signed up for Aisha Voice Order at
 * /aisha, what it has paid, and where it is in the set-up.
 *
 * Read-only. The owner's secret setup link is never sent to this screen.
 */
import React, { useEffect, useMemo, useState } from 'react'

interface AishaPayment {
  plan: string
  amount_rm: number
  paid_at: string | null
}

interface AishaSubscription {
  id: string
  status: string
  restaurant_name: string
  table_count: number
  owner_name: string
  email: string
  phone: string
  plan: string
  shop_code: string | null
  paid_until: string | null
  created_at: string | null
  expired: boolean
  menu_items: { name?: string; price?: number; category?: string }[]
  payments: AishaPayment[]
  paid_total_rm: number
  last_paid_at: string | null
}

interface AishaData {
  summary: {
    total: number
    paid: number
    live: number
    awaiting_menu: number
    awaiting_payment: number
    expired: number
    revenue_rm: number
  }
  subscriptions: AishaSubscription[]
  today: string
}

type Filter = 'paid' | 'all' | 'awaiting_payment'

const STATUS: Record<string, { label: string; tone: string }> = {
  live: { label: 'Aktif', tone: 'bg-green-100 text-green-700' },
  awaiting_menu: { label: 'Menunggu menu', tone: 'bg-yellow-100 text-yellow-700' },
  paid: { label: 'Sedang disediakan', tone: 'bg-blue-100 text-blue-700' },
  awaiting_payment: { label: 'Belum bayar', tone: 'bg-gray-200 text-gray-600' },
  cancelled: { label: 'Dibatalkan', tone: 'bg-gray-200 text-gray-600' },
  expired: { label: 'Tamat tempoh', tone: 'bg-red-100 text-red-700' },
}

const PLAN: Record<string, string> = { monthly: 'Bulanan', yearly: 'Tahunan' }

const rm = (value: number) => `RM${value.toLocaleString('en-MY', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

function day(value: string | null): string {
  if (!value) return '—'
  const d = new Date(value.length === 10 ? `${value}T00:00:00` : value)
  return Number.isNaN(d.getTime()) ? value : d.toLocaleDateString('ms-MY', { day: 'numeric', month: 'short', year: 'numeric' })
}

const waLink = (phone: string) => `https://wa.me/${phone.replace(/\D/g, '').replace(/^0/, '60')}`

export default function AishaPanel({
  apiFetch,
}: {
  apiFetch: (path: string, options?: RequestInit) => Promise<AishaData>
}) {
  const [data, setData] = useState<AishaData | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [filter, setFilter] = useState<Filter>('paid')
  const [query, setQuery] = useState('')
  const [openId, setOpenId] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    apiFetch('/api/v1/aisha/admin/subscriptions')
      .then((d) => alive && setData(d))
      .catch((err: Error) => alive && setFailed(err.message || 'Tidak dapat dimuatkan'))
    return () => {
      alive = false
    }
  }, [apiFetch])

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase()
    return (data?.subscriptions || []).filter((s) => {
      if (filter === 'paid' && s.payments.length === 0) return false
      if (filter === 'awaiting_payment' && s.payments.length > 0) return false
      if (!q) return true
      return [s.restaurant_name, s.owner_name, s.email, s.phone, s.shop_code || '']
        .some((v) => v.toLowerCase().includes(q))
    })
  }, [data, filter, query])

  if (failed) return <p className="text-center py-12 text-red-600">{failed}</p>
  if (!data) return <p className="text-center py-12 text-gray-400">Memuatkan…</p>

  const s = data.summary
  const cards = [
    { label: 'Pelanggan berbayar', value: String(s.paid) },
    { label: 'Aktif', value: String(s.live) },
    { label: 'Menunggu menu', value: String(s.awaiting_menu) },
    { label: 'Tamat tempoh', value: String(s.expired) },
    { label: 'Jumlah diterima', value: rm(s.revenue_rm) },
  ]
  const filters: { key: Filter; label: string }[] = [
    { key: 'paid', label: `Sudah bayar (${s.paid})` },
    { key: 'awaiting_payment', label: `Belum bayar (${s.total - s.paid})` },
    { key: 'all', label: `Semua (${s.total})` },
  ]

  return (
    <div className="space-y-4">
      <h2 className="text-base font-semibold text-gray-700">Pelanggan Aisha Voice Order</h2>

      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        {cards.map((c) => (
          <div key={c.label} className="bg-white border rounded-xl p-4">
            <p className="text-xs text-gray-500">{c.label}</p>
            <p className="text-xl font-bold text-gray-800 mt-1">{c.value}</p>
          </div>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {filters.map((f) => (
          <button
            key={f.key}
            onClick={() => setFilter(f.key)}
            className={`text-sm px-3 py-1.5 rounded-full border ${
              filter === f.key ? 'bg-gray-800 text-white border-gray-800' : 'bg-white text-gray-600'
            }`}
          >
            {f.label}
          </button>
        ))}
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Cari nama, e-mel, telefon, kod…"
          aria-label="Cari pelanggan Aisha"
          className="flex-1 min-w-[180px] text-sm border rounded-lg px-3 py-1.5 bg-white"
        />
      </div>

      {rows.length === 0 ? (
        <p className="text-center py-12 text-gray-400">
          {s.total === 0 ? 'Belum ada pelanggan Aisha.' : 'Tiada pelanggan dalam senarai ini.'}
        </p>
      ) : (
        <div className="space-y-2">
          {rows.map((sub) => {
            const st = STATUS[sub.expired ? 'expired' : sub.status] || { label: sub.status, tone: 'bg-gray-200 text-gray-600' }
            const open = openId === sub.id
            return (
              <div key={sub.id} className="bg-white border rounded-xl">
                <button
                  onClick={() => setOpenId(open ? null : sub.id)}
                  aria-expanded={open}
                  className="w-full text-left px-4 py-3 flex flex-wrap items-center gap-x-4 gap-y-1"
                >
                  <span className="font-medium text-gray-800 flex-1 min-w-[160px]">{sub.restaurant_name}</span>
                  <span className={`text-xs px-2 py-0.5 rounded-full ${st.tone}`}>{st.label}</span>
                  <span className="text-sm text-gray-600">{PLAN[sub.plan] || sub.plan}</span>
                  <span className="text-sm text-gray-600">{rm(sub.paid_total_rm)}</span>
                  <span className="text-sm text-gray-500">hingga {day(sub.paid_until)}</span>
                  <span className="text-gray-400 text-sm">{open ? '▲' : '▼'}</span>
                </button>

                {open && (
                  <div className="border-t px-4 py-3 grid md:grid-cols-3 gap-4 text-sm">
                    <div className="space-y-1">
                      <p className="text-xs font-medium text-gray-500">Pemilik</p>
                      <p className="text-gray-800">{sub.owner_name}</p>
                      <p>
                        <a href={`mailto:${sub.email}`} className="text-blue-600 hover:underline break-all">
                          {sub.email}
                        </a>
                      </p>
                      <p>
                        <a href={waLink(sub.phone)} target="_blank" rel="noreferrer" className="text-blue-600 hover:underline">
                          {sub.phone} (WhatsApp)
                        </a>
                      </p>
                      <p className="text-gray-600">Daftar: {day(sub.created_at)}</p>
                      <p className="text-gray-600">Meja: {sub.table_count}</p>
                      <p className="text-gray-600">Kod restoran: {sub.shop_code || '—'}</p>
                    </div>

                    <div className="space-y-1">
                      <p className="text-xs font-medium text-gray-500">Bayaran ({sub.payments.length})</p>
                      {sub.payments.length === 0 ? (
                        <p className="text-gray-400">Belum ada bayaran.</p>
                      ) : (
                        sub.payments.map((p, i) => (
                          <p key={i} className="text-gray-700">
                            {day(p.paid_at)} · {PLAN[p.plan] || p.plan} · {rm(p.amount_rm)}
                          </p>
                        ))
                      )}
                    </div>

                    <div className="space-y-1">
                      <p className="text-xs font-medium text-gray-500">Menu ({sub.menu_items.length} item)</p>
                      {sub.menu_items.length === 0 ? (
                        <p className="text-gray-400">Menu belum dihantar.</p>
                      ) : (
                        <div className="max-h-48 overflow-y-auto">
                          {sub.menu_items.map((item, i) => (
                            <p key={i} className="text-gray-700 flex justify-between gap-3">
                              <span>{item.name}</span>
                              <span className="text-gray-500">{typeof item.price === 'number' ? rm(item.price) : ''}</span>
                            </p>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
