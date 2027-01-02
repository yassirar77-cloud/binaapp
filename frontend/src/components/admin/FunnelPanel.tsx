'use client'

/**
 * Admin → Corong: how many people reach each step from opening /create to
 * a successful payment, and where they stop.
 *
 * Counts only. The backend stores one number per day per step — no
 * account, no address, nothing typed — so this screen cannot show who.
 */
import React, { useEffect, useState } from 'react'

interface FunnelStep {
  event: string
  count: number
  from_previous_pct: number | null
  from_first_pct: number | null
}

interface FunnelData {
  available: boolean
  events: string[]
  today: string
  days: { day: string; counts: Record<string, number> }[]
  // generate_outcomes is absent while an older backend is still live.
  windows: Record<'7' | '30', { steps: FunnelStep[]; generate_outcomes?: { event: string; count: number }[] }>
}

export const FUNNEL_STEP_LABELS: Record<string, string> = {
  create_viewed: 'Buka halaman Bina',
  name_filled: 'Isi nama kedai',
  story_filled: 'Isi cerita kedai',
  generate_clicked: 'Tekan Jana',
  preview_ready: 'Pratonton siap',
  publish_clicked: 'Tekan Terbit',
  payment_started: 'Mula bayar',
  payment_success: 'Bayaran berjaya',
}

/** What a press on Jana led to: started, or the check that stopped it. */
export const GENERATE_OUTCOME_LABELS: Record<string, string> = {
  generate_started: 'Binaan bermula',
  stop_name: 'Nama kedai kosong',
  stop_story: 'Cerita terlalu pendek',
  stop_whatsapp_missing: 'Tiada nombor WhatsApp',
  stop_whatsapp_invalid: 'Nombor WhatsApp tidak sah',
  stop_menu: 'Tiada item menu (kedai makan)',
  stop_signed_out: 'Belum log masuk',
  stop_account_loading: 'Akaun masih dimuatkan (tiada mesej)',
  stop_no_plan: 'Tiada pelan aktif',
  stop_site_limit: 'Had laman web dicapai',
  stop_build_cap: 'Had binaan / binaan lain berjalan',
  stop_location: 'Lokasi tidak sepadan',
  stop_questions: 'Ditanya soalan tambahan',
  stop_error: 'Ralat pelayan atau sambungan',
}

const label = (event: string) => FUNNEL_STEP_LABELS[event] || event
const pct = (value: number | null) => (value === null ? '—' : `${value}%`)

export default function FunnelPanel({ apiFetch }: { apiFetch: (path: string) => Promise<FunnelData> }) {
  const [data, setData] = useState<FunnelData | null>(null)
  const [error, setError] = useState('')
  const [windowDays, setWindowDays] = useState<'7' | '30'>('7')

  useEffect(() => {
    let cancelled = false
    apiFetch('/api/v1/admin/funnel?days=30')
      .then((d) => { if (!cancelled) setData(d) })
      .catch(() => { if (!cancelled) setError('Gagal memuatkan data corong.') })
    return () => { cancelled = true }
  }, [apiFetch])

  if (error) return <p className="text-center py-12 text-red-500">{error}</p>
  if (!data) return <p className="text-center py-12 text-gray-400">Memuatkan…</p>

  const steps = data.windows[windowDays].steps
  const top = Math.max(1, ...steps.map((s) => s.count))
  const outcomes = data.windows[windowDays].generate_outcomes || []
  const started = outcomes.find((o) => o.event === 'generate_started')?.count ?? 0
  const stops = outcomes
    .filter((o) => o.event !== 'generate_started' && o.count > 0)
    .sort((a, b) => b.count - a.count)
  // The biggest loss between two neighbouring steps: where to look first.
  const worst = steps
    .filter((s) => s.from_previous_pct !== null)
    .sort((a, b) => (a.from_previous_pct as number) - (b.from_previous_pct as number))[0]

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h2 className="text-base font-semibold text-gray-700">Corong daftar → terbit</h2>
          <p className="text-xs text-gray-500">
            Kiraan sahaja, mengikut hari (waktu Malaysia). Tiada akaun, alamat IP atau isi borang disimpan.
            Pelawat yang menghidupkan Do-Not-Track tidak dikira.
          </p>
        </div>
        <div className="flex gap-1">
          {(['7', '30'] as const).map((w) => (
            <button
              key={w}
              onClick={() => setWindowDays(w)}
              className={`px-3 py-1.5 text-sm rounded-lg border ${windowDays === w ? 'bg-blue-600 border-blue-600 text-white' : 'bg-white border-gray-200 text-gray-600'}`}
            >
              {w} hari
            </button>
          ))}
        </div>
      </div>

      {!data.available && (
        <div className="border border-yellow-200 bg-yellow-50 rounded-lg p-3 text-sm text-yellow-800">
          Jadual kiraan belum boleh dibaca. Jalankan migrasi <code>079_funnel_daily_counts.sql</code> di Supabase;
          sehingga itu angka di bawah bermaksud &quot;tidak diketahui&quot;, bukan sifar.
        </div>
      )}

      <div className="bg-white border rounded-lg overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-gray-500 border-b">
              <th className="px-3 py-2 font-medium">Langkah</th>
              <th className="px-3 py-2 font-medium text-right">Bilangan</th>
              <th className="px-3 py-2 font-medium text-right whitespace-nowrap">% dari langkah sebelum</th>
              <th className="px-3 py-2 font-medium text-right whitespace-nowrap">% dari langkah pertama</th>
              <th className="px-3 py-2 font-medium w-1/3 hidden md:table-cell" />
            </tr>
          </thead>
          <tbody>
            {steps.map((s, i) => (
              <tr key={s.event} className="border-b last:border-0">
                <td className="px-3 py-2 text-gray-800 whitespace-nowrap">{i + 1}. {label(s.event)}</td>
                <td className="px-3 py-2 text-right font-semibold text-gray-900">{s.count}</td>
                <td className={`px-3 py-2 text-right ${worst && worst.event === s.event && s.count < top ? 'text-red-600 font-semibold' : 'text-gray-600'}`}>
                  {pct(s.from_previous_pct)}
                </td>
                <td className="px-3 py-2 text-right text-gray-600">{pct(s.from_first_pct)}</td>
                <td className="px-3 py-2 hidden md:table-cell">
                  <div className="h-2 bg-gray-100 rounded-full overflow-hidden">
                    <div className="h-full bg-blue-500 rounded-full" style={{ width: `${Math.round((s.count / top) * 100)}%` }} />
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {worst && worst.from_previous_pct !== null && worst.from_previous_pct < 100 && (
        <p className="text-sm text-gray-600">
          Paling ramai berhenti sebelum <b>{label(worst.event)}</b>: hanya {worst.from_previous_pct}% daripada
          langkah sebelumnya sampai ke sini ({windowDays} hari lepas).
        </p>
      )}

      <div>
        <h3 className="text-sm font-semibold text-gray-700">Kenapa Jana berhenti</h3>
        <p className="text-xs text-gray-500 mb-2">
          Sebab sahaja, sekali bagi setiap tab. Orang yang dihentikan boleh betulkan dan cuba lagi, jadi
          jumlahnya tidak semestinya sama dengan &quot;Tekan Jana&quot;. Perlu migrasi <code>081_funnel_generate_outcomes.sql</code>.
        </p>
        <div className="bg-white border rounded-lg overflow-x-auto">
          <table className="w-full text-sm">
            <tbody>
              <tr className="border-b last:border-0">
                <td className="px-3 py-2 text-gray-800">{GENERATE_OUTCOME_LABELS.generate_started}</td>
                <td className="px-3 py-2 text-right font-semibold text-green-700">{started}</td>
              </tr>
              {stops.map((o) => (
                <tr key={o.event} className="border-b last:border-0">
                  <td className="px-3 py-2 text-gray-800">{GENERATE_OUTCOME_LABELS[o.event] || o.event}</td>
                  <td className="px-3 py-2 text-right font-semibold text-gray-900">{o.count}</td>
                </tr>
              ))}
              {stops.length === 0 && (
                <tr><td colSpan={2} className="px-3 py-2 text-gray-400">Tiada sebab berhenti direkodkan dalam {windowDays} hari lepas.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div>
        <h3 className="text-sm font-semibold text-gray-700 mb-2">Mengikut hari</h3>
        <div className="bg-white border rounded-lg overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b">
                <th className="px-3 py-2 font-medium">Hari</th>
                {data.events.map((e) => (
                  <th key={e} className="px-3 py-2 font-medium text-right whitespace-nowrap">{label(e)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.days.map((d) => (
                <tr key={d.day} className="border-b last:border-0">
                  <td className="px-3 py-1.5 text-gray-700 whitespace-nowrap">{d.day}</td>
                  {data.events.map((e) => (
                    <td key={e} className={`px-3 py-1.5 text-right ${d.counts[e] ? 'text-gray-900' : 'text-gray-300'}`}>{d.counts[e] || 0}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
