'use client'

import { adminFetch } from '@/lib/admin-fetch'
import { useState, useEffect, useCallback, useMemo } from 'react'
import toast from 'react-hot-toast'
import { Card, SearchInput, FilterChip, Badge, LoadingSpinner, EmptyState } from '@/components/ui/Card'
import { formatCurrency, formatDate } from '@/lib/utils'
import type { AishaCustomer, AishaSummary } from '@/lib/aisha'

type Filter = 'paid' | 'trial' | 'not_paid' | 'all'

const statusConfig: Record<string, { color: 'green' | 'yellow' | 'red' | 'blue' | 'gray'; label: string }> = {
  live: { color: 'green', label: 'Live' },
  awaiting_menu: { color: 'yellow', label: 'Waiting for menu' },
  paid: { color: 'blue', label: 'Setting up' },
  awaiting_payment: { color: 'gray', label: 'Not paid' },
  cancelled: { color: 'gray', label: 'Cancelled' },
  expired: { color: 'red', label: 'Expired' },
}

const planLabel: Record<string, string> = { monthly: 'Monthly', yearly: 'Yearly' }
const EMPTY: AishaSummary = { total: 0, paid: 0, trial: 0, live: 0, awaiting_menu: 0, expired: 0, not_paid: 0, revenue_rm: 0 }

const whatsapp = (phone: string) => `https://wa.me/${phone.replace(/\D/g, '').replace(/^0/, '60')}`

export function AishaPage() {
  const [customers, setCustomers] = useState<AishaCustomer[]>([])
  const [summary, setSummary] = useState<AishaSummary>(EMPTY)
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<Filter>('paid')
  const [openId, setOpenId] = useState<string | null>(null)

  const fetchData = useCallback(async () => {
    try {
      const data = await adminFetch('/api/aisha')
      setCustomers(data.customers ?? [])
      setSummary(data.summary ?? EMPTY)
      setFailed(false)
    } catch (err) {
      console.error('Failed to fetch Aisha customers:', err)
      setFailed(true)
      toast.error('Failed to load Aisha customers')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchData()
  }, [fetchData])

  const shown = useMemo(() => {
    const q = search.trim().toLowerCase()
    return customers.filter(c => {
      if (filter === 'paid' && c.paid_total_rm <= 0) return false
      if (filter === 'trial' && !c.trial) return false
      if (filter === 'not_paid' && c.payments.length > 0) return false
      if (!q) return true
      return [c.restaurant_name, c.owner_name, c.email, c.phone, c.shop_code ?? '']
        .some(v => v.toLowerCase().includes(q))
    })
  }, [customers, filter, search])

  return (
    <div className="space-y-4">
      <h2 className="text-lg font-semibold text-white">Aisha Voice Order</h2>

      <Card>
        <div className="grid grid-cols-2 gap-3 text-center">
          <div>
            <p className="text-2xl font-bold text-white">{summary.paid}</p>
            <p className="text-xs text-gray-400">Paying customers</p>
          </div>
          <div>
            <p className="text-2xl font-bold text-green-400">{summary.live}</p>
            <p className="text-xs text-gray-400">Live</p>
          </div>
          <div>
            <p className="text-2xl font-bold text-yellow-400">{summary.awaiting_menu}</p>
            <p className="text-xs text-gray-400">Waiting for menu</p>
          </div>
          <div>
            <p className="text-2xl font-bold text-red-400">{summary.expired}</p>
            <p className="text-xs text-gray-400">Expired</p>
          </div>
        </div>
        <div className="mt-3 pt-3 border-t border-gray-800 text-center">
          <p className="text-sm text-gray-400">
            Total received: <span className="text-white font-semibold">{formatCurrency(summary.revenue_rm)}</span>
            <span className="mx-2">&#183;</span>
            Free trials: <span className="text-white font-semibold">{summary.trial ?? 0}</span>
          </p>
        </div>
      </Card>

      <SearchInput value={search} onChange={setSearch} placeholder="Search name, email, phone or code..." />

      <div className="flex gap-2 overflow-x-auto pb-1 -mx-1 px-1">
        <FilterChip label={`Paid (${summary.paid})`} active={filter === 'paid'} onClick={() => setFilter('paid')} />
        <FilterChip label={`Free trial (${summary.trial ?? 0})`} active={filter === 'trial'} onClick={() => setFilter('trial')} />
        <FilterChip label={`Not paid (${summary.not_paid})`} active={filter === 'not_paid'} onClick={() => setFilter('not_paid')} />
        <FilterChip label={`All (${summary.total})`} active={filter === 'all'} onClick={() => setFilter('all')} />
      </div>

      {loading ? (
        <LoadingSpinner />
      ) : failed ? (
        <EmptyState message="Could not load Aisha customers. Pull to refresh or try again." />
      ) : shown.length === 0 ? (
        <EmptyState message={summary.total === 0 ? 'No Aisha customers yet' : 'No customers in this list'} />
      ) : (
        <div className="space-y-2">
          {shown.map(c => {
            const cfg = statusConfig[c.expired ? 'expired' : c.status] || { color: 'gray' as const, label: c.status }
            const open = openId === c.id
            return (
              <Card key={c.id}>
                <button
                  type="button"
                  onClick={() => setOpenId(open ? null : c.id)}
                  aria-expanded={open}
                  className="w-full text-left"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-semibold text-white truncate">{c.restaurant_name}</p>
                      <p className="text-xs text-gray-400 mt-0.5">{c.owner_name}</p>
                    </div>
                    <Badge color={cfg.color}>{cfg.label}</Badge>
                  </div>
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 mt-2 text-xs text-gray-500">
                    <span>{planLabel[c.plan] || c.plan}</span>
                    <span>&#183;</span>
                    <span>{c.trial ? 'Free trial' : `${formatCurrency(c.paid_total_rm)} paid`}</span>
                    {c.paid_until && (
                      <>
                        <span>&#183;</span>
                        <span>until {formatDate(c.paid_until)}</span>
                      </>
                    )}
                    <span className="ml-auto text-gray-600">{open ? 'Hide' : 'View all'}</span>
                  </div>
                </button>

                {open && (
                  <div className="mt-3 pt-3 border-t border-gray-800 space-y-3 text-xs">
                    <div className="space-y-1">
                      <p className="text-gray-500">Contact</p>
                      <a href={`mailto:${c.email}`} className="block text-brand-orange break-all">{c.email}</a>
                      <a href={whatsapp(c.phone)} target="_blank" rel="noopener noreferrer" className="block text-brand-orange">
                        {c.phone} (WhatsApp)
                      </a>
                    </div>
                    <div className="grid grid-cols-3 gap-2 text-gray-300">
                      <div>
                        <p className="text-gray-500">Signed up</p>
                        <p>{formatDate(c.created_at)}</p>
                      </div>
                      <div>
                        <p className="text-gray-500">Tables</p>
                        <p>{c.table_count}</p>
                      </div>
                      <div>
                        <p className="text-gray-500">Restaurant code</p>
                        <p>{c.shop_code || '—'}</p>
                      </div>
                    </div>
                    <div className="space-y-1">
                      <p className="text-gray-500">Payments ({c.payments.length})</p>
                      {c.payments.length === 0 ? (
                        <p className="text-gray-600">No payment yet.</p>
                      ) : (
                        c.payments.map((p, i) => (
                          <p key={i} className="text-gray-300 flex justify-between gap-3">
                            <span>{p.paid_at ? formatDate(p.paid_at) : '—'} · {planLabel[p.plan] || p.plan}</span>
                            <span>{p.amount_rm === 0 ? 'Free month' : formatCurrency(p.amount_rm)}</span>
                          </p>
                        ))
                      )}
                    </div>
                    <div className="space-y-1">
                      <p className="text-gray-500">Menu ({c.menu_items.length} items)</p>
                      {c.menu_items.length === 0 ? (
                        <p className="text-gray-600">Menu not sent yet.</p>
                      ) : (
                        <div className="max-h-56 overflow-y-auto pr-1">
                          {c.menu_items.map((item, i) => (
                            <p key={i} className="text-gray-300 flex justify-between gap-3">
                              <span>{item.name}</span>
                              <span className="text-gray-500">{item.price === null ? '' : formatCurrency(item.price)}</span>
                            </p>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </Card>
            )
          })}
        </div>
      )}
    </div>
  )
}
