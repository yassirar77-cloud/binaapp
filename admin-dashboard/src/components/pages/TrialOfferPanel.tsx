'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import toast from 'react-hot-toast'
import { Badge, Button, Card, EmptyState, LoadingSpinner, Modal } from '@/components/ui'
import { authHeaders } from '@/lib/require-founder'
import { formatDate } from '@/lib/utils'

const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'https://binaapp-backend.onrender.com'
const BATCH = 5

type Trial = {
  state: 'none' | 'offered' | 'active' | 'ended' | 'lapsed'
  emailed_at: string | null
  email_error: string | null
  days_left: number | null
}

type Candidate = {
  id: string
  full_name: string | null
  business_name: string | null
  created_at: string
  email: string | null
  published_sites: number
  draft_sites: number
  trial: Trial
}

type SendResult = { user_id: string; result: string; error?: string }

const stateLabel: Record<Trial['state'], { text: string; color: 'gray' | 'green' | 'blue' | 'orange' }> = {
  none: { text: 'Not offered', color: 'gray' },
  offered: { text: 'Offered', color: 'blue' },
  active: { text: 'Trial live', color: 'green' },
  ended: { text: 'Trial ended', color: 'orange' },
  lapsed: { text: 'Offer lapsed', color: 'gray' },
}

function canSend(u: Candidate): boolean {
  return !!u.email && (u.trial.state === 'none' || (u.trial.state === 'offered' && !u.trial.emailed_at))
}

export function TrialOfferPanel({ onClose }: { onClose: () => void }) {
  const [since, setSince] = useState('2026-12-17')
  const [users, setUsers] = useState<Candidate[]>([])
  const [loading, setLoading] = useState(true)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [preview, setPreview] = useState<{ subject: string; html: string } | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [sending, setSending] = useState(false)
  const [progress, setProgress] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await fetch(`${API_BASE}/api/v1/admin/publish-trial/candidates?since=${since}`, {
        headers: authHeaders(),
      })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data = await res.json()
      const list: Candidate[] = data.users ?? []
      setUsers(list)
      setSelected(new Set(list.filter(canSend).map(u => u.id)))
    } catch (err) {
      console.error('[TrialOffer] load failed', err)
      toast.error('Could not load free users. Sign in again?')
    } finally {
      setLoading(false)
    }
  }, [since])

  useEffect(() => {
    load()
  }, [load])

  const showPreview = async () => {
    try {
      const res = await fetch(`${API_BASE}/api/v1/admin/publish-trial/email-preview`, { headers: authHeaders() })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      setPreview(await res.json())
    } catch {
      toast.error('Could not load the email preview')
    }
  }

  const chosen = useMemo(() => users.filter(u => selected.has(u.id)), [users, selected])

  const send = async () => {
    setConfirming(false)
    setSending(true)
    const ids = chosen.map(u => u.id)
    const all: SendResult[] = []
    try {
      for (let i = 0; i < ids.length; i += BATCH) {
        setProgress(`Sending ${Math.min(i + BATCH, ids.length)} / ${ids.length}…`)
        const res = await fetch(`${API_BASE}/api/v1/admin/publish-trial/send`, {
          method: 'POST',
          headers: { ...authHeaders(), 'Content-Type': 'application/json' },
          body: JSON.stringify({ user_ids: ids.slice(i, i + BATCH) }),
        })
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const data = await res.json()
        all.push(...(data.results ?? []))
      }
    } catch (err) {
      console.error('[TrialOffer] send failed', err)
      toast.error('Sending stopped part-way. Reload to see who got it.')
    } finally {
      const sent = all.filter(r => r.result === 'sent').length
      const other = all.length - sent
      toast.success(`${sent} email${sent === 1 ? '' : 's'} sent${other ? `, ${other} skipped/failed` : ''}`)
      setSending(false)
      setProgress('')
      load()
    }
  }

  const toggle = (id: string) =>
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold text-white">7-day publish trial</h2>
        <button onClick={onClose} className="text-sm text-gray-400 hover:text-white">Back</button>
      </div>

      <Card>
        <p className="text-sm text-gray-300">
          Free users who joined since the date below. Sending grants a 7-day trial (it starts
          when they first publish) and emails them in Bahasa Malaysia. After 7 days their site
          shows the upgrade page until they take Starter RM5.
        </p>
        <div className="flex items-center gap-2 mt-3">
          <label className="text-xs text-gray-400" htmlFor="trial-since">Joined since</label>
          <input
            id="trial-since"
            type="date"
            value={since}
            onChange={e => setSince(e.target.value)}
            className="bg-gray-900 border border-gray-700 rounded-lg px-2 py-1 text-sm text-white"
          />
          <Button size="sm" variant="secondary" onClick={showPreview}>Preview email</Button>
        </div>
      </Card>

      {loading ? (
        <LoadingSpinner />
      ) : users.length === 0 ? (
        <EmptyState message="No free users joined in this period" />
      ) : (
        <>
          <div className="flex items-center justify-between text-xs text-gray-400">
            <span>{users.length} free users · {chosen.length} selected</span>
            <div className="flex gap-3">
              <button onClick={() => setSelected(new Set(users.filter(canSend).map(u => u.id)))}>Select all</button>
              <button onClick={() => setSelected(new Set())}>Clear</button>
            </div>
          </div>
          <div className="space-y-2">
            {users.map(u => {
              const st = stateLabel[u.trial.state]
              const sendable = canSend(u)
              return (
                <Card key={u.id}>
                  <label className={`flex items-start gap-3 ${sendable ? 'cursor-pointer' : 'opacity-60'}`}>
                    <input
                      type="checkbox"
                      className="mt-1 h-4 w-4 accent-orange-600"
                      checked={selected.has(u.id)}
                      disabled={!sendable || sending}
                      onChange={() => toggle(u.id)}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-start justify-between gap-2">
                        <p className="text-sm font-semibold text-white truncate">{u.full_name || 'No name'}</p>
                        <Badge color={st.color}>
                          {st.text}{u.trial.state === 'active' && u.trial.days_left != null ? ` · ${u.trial.days_left}d` : ''}
                        </Badge>
                      </div>
                      <p className="text-xs text-gray-400 truncate">{u.email || 'No email on file'}</p>
                      <p className="text-xs text-gray-500 mt-1">
                        Joined {formatDate(u.created_at)} · {u.published_sites} live · {u.draft_sites} draft
                        {u.trial.emailed_at ? ` · emailed ${formatDate(u.trial.emailed_at)}` : ''}
                        {u.trial.email_error ? ` · ${u.trial.email_error}` : ''}
                      </p>
                    </div>
                  </label>
                </Card>
              )
            })}
          </div>
          <div className="sticky bottom-24 pt-2">
            <Button fullWidth loading={sending} disabled={!chosen.length || sending} onClick={() => setConfirming(true)}>
              {sending ? progress : `Send trial email to ${chosen.length}`}
            </Button>
          </div>
        </>
      )}

      <Modal
        open={confirming}
        onClose={() => setConfirming(false)}
        title={`Email ${chosen.length} user${chosen.length === 1 ? '' : 's'}?`}
        description="Each gets a 7-day publish trial and the email below. This cannot be unsent."
        footer={
          <div className="flex gap-2 justify-end">
            <Button variant="secondary" onClick={() => setConfirming(false)}>Cancel</Button>
            <Button onClick={send}>Send now</Button>
          </div>
        }
      >
        <ul className="text-sm text-gray-300 max-h-48 overflow-y-auto space-y-1">
          {chosen.map(u => (
            <li key={u.id} className="truncate">{u.full_name || 'No name'} — {u.email}</li>
          ))}
        </ul>
      </Modal>

      <Modal open={!!preview} onClose={() => setPreview(null)} title={preview?.subject} size="lg">
        {preview && (
          <iframe title="Email preview" srcDoc={preview.html} sandbox="" className="w-full h-[60vh] rounded-lg bg-white" />
        )}
      </Modal>
    </div>
  )
}
