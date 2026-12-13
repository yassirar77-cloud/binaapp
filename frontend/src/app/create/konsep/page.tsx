'use client'

/**
 * Three design concepts for one restaurant description.
 *
 * describe → real backend stages → three concept previews → choose one.
 * The page holds no design logic: the backend returns concept names, why
 * each suits the restaurant, check results and the rendered page. The
 * preview runs in a sandboxed frame with an opaque origin, so a preview
 * can never read this app's session.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Link from 'next/link'
import toast from 'react-hot-toast'
import { Check, Loader2, Monitor, Smartphone, Tablet, AlertTriangle } from 'lucide-react'
import {
  DEVICE_WIDTHS, MAX_DESCRIPTION, POLL_INTERVAL_MS, STAGE_LABELS, checkSummary, frameScale, getGeneration, getPreviewHtml,
  intakeProblem, selectVersion, shouldKeepPolling, stageStates, startConcepts, SiteDocumentsError,
  type ConceptIntake, type ConceptSummary, type Device, type GenerationStatus, type StageKey,
} from '@/lib/siteDocuments'

const EXAMPLE =
  'Restoran Haji Ali Maju, kedai mamak kat Seksyen 7 Shah Alam, bukak 24 jam. Roti canai kami tebar sendiri tiap pagi. ' +
  'Roti canai kosong RM1.50, roti telur RM2.80, nasi kandar ayam goreng RM9.50, teh tarik RM2.50. ' +
  'Order WhatsApp 01X-XXX XXXX. Alamat: 12, Jalan Plumbum 7/101, 40000 Shah Alam, Selangor.'

const DEVICES: Array<{ key: Device; label: string; Icon: typeof Smartphone }> = [
  { key: 'mobile', label: 'Telefon', Icon: Smartphone },
  { key: 'tablet', label: 'Tablet', Icon: Tablet },
  { key: 'desktop', label: 'Desktop', Icon: Monitor },
]

type Phase = 'form' | 'running' | 'ready' | 'failed'

export default function KonsepPage() {
  const [intake, setIntake] = useState<ConceptIntake>({ description: '' })
  const [showMore, setShowMore] = useState(false)
  const [phase, setPhase] = useState<Phase>('form')
  const [stages, setStages] = useState<string[]>(Object.keys(STAGE_LABELS))
  const [status, setStatus] = useState<GenerationStatus | null>(null)
  const [siteId, setSiteId] = useState('')
  const [failure, setFailure] = useState('')
  const [activeId, setActiveId] = useState('')
  const [device, setDevice] = useState<Device>('mobile')
  const [previews, setPreviews] = useState<Record<string, string>>({})
  const [previewError, setPreviewError] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [selecting, setSelecting] = useState(false)
  const [frameWidth, setFrameWidth] = useState(0)
  const stageRef = useRef<HTMLDivElement>(null)
  const pollRef = useRef<{ cancelled: boolean } | null>(null)

  const concepts: ConceptSummary[] = status?.result?.concepts || []
  const active = concepts.find(c => c.version_id === activeId) || null
  const problem = intakeProblem(intake)

  useEffect(() => () => { if (pollRef.current) pollRef.current.cancelled = true }, [])

  // The preview column's width decides how far a wide frame is scaled down.
  useEffect(() => {
    const el = stageRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(entries => setFrameWidth(Math.floor(entries[0].contentRect.width)))
    observer.observe(el)
    return () => observer.disconnect()
  }, [phase])

  const poll = useCallback(async (generationId: string) => {
    const handle = { cancelled: false }
    if (pollRef.current) pollRef.current.cancelled = true
    pollRef.current = handle
    const startedAt = Date.now()
    let latest: GenerationStatus | null = null
    let misses = 0
    while (!handle.cancelled && shouldKeepPolling(latest, startedAt, Date.now())) {
      await new Promise(resolve => setTimeout(resolve, POLL_INTERVAL_MS))
      if (handle.cancelled) return
      try {
        latest = await getGeneration(generationId)
        misses = 0
        setStatus(latest)
      } catch (err) {
        misses += 1
        if (misses >= 5) {
          setFailure(err instanceof SiteDocumentsError ? err.message : 'Sambungan terputus. Sila cuba lagi.')
          setPhase('failed')
          return
        }
      }
    }
    if (handle.cancelled) return
    if (latest?.status === 'completed' && latest.result?.concepts.length) {
      setActiveId(latest.result.concepts[0].version_id)
      setPhase('ready')
    } else {
      setFailure(latest?.error?.message || 'Penjanaan mengambil masa terlalu lama. Sila cuba lagi.')
      setPhase('failed')
    }
  }, [])

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (problem || phase === 'running') return
    setPhase('running')
    setStatus(null)
    setFailure('')
    setPreviews({})
    setSelectedId('')
    try {
      const started = await startConcepts(intake)
      setSiteId(started.site_id)
      setStages(started.stages)
      void poll(started.generation_id)
    } catch (err) {
      setFailure(err instanceof SiteDocumentsError ? err.message : 'Permintaan tidak berjaya. Sila cuba lagi.')
      setPhase('failed')
    }
  }

  // Load a concept's rendered page the first time it is opened.
  useEffect(() => {
    if (!siteId || !activeId || previews[activeId]) return
    let cancelled = false
    setPreviewError('')
    getPreviewHtml(siteId, activeId)
      .then(result => { if (!cancelled) setPreviews(current => ({ ...current, [activeId]: result.html })) })
      .catch(err => { if (!cancelled) setPreviewError(err instanceof SiteDocumentsError ? err.message : 'Pratonton tidak dapat dimuatkan.') })
    return () => { cancelled = true }
  }, [siteId, activeId, previews])

  const choose = async () => {
    if (!active || selecting) return
    setSelecting(true)
    try {
      await selectVersion(siteId, active.version_id)
      setSelectedId(active.version_id)
      toast.success(`Konsep "${active.name}" dipilih dan disimpan.`)
    } catch (err) {
      toast.error(err instanceof SiteDocumentsError ? err.message : 'Tidak dapat menyimpan pilihan. Sila cuba lagi.')
    } finally {
      setSelecting(false)
    }
  }

  const states = useMemo(() => stageStates(stages, status), [stages, status])
  const scale = frameScale(device, frameWidth)
  const width = DEVICE_WIDTHS[device]
  const frameHeight = device === 'mobile' ? 780 : device === 'tablet' ? 900 : 860

  return (
    <div className="min-h-screen bg-[#F6F3EC] text-[#1B1915]">
      <header className="border-b border-[#1B1915]/10 bg-[#F6F3EC]">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-5 py-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-[#9A3B12]">BinaApp · Restoran</p>
            <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Tiga konsep untuk restoran anda</h1>
          </div>
          <Link href="/create" className="text-sm font-medium underline underline-offset-4 hover:text-[#9A3B12]">Kembali</Link>
        </div>
      </header>

      <main className="mx-auto grid max-w-7xl gap-8 px-5 py-8 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
        <section aria-label="Maklumat dan konsep" className="space-y-6">
          {(phase === 'form' || phase === 'failed') && (
            <form onSubmit={submit} className="space-y-5">
              <div>
                <label htmlFor="description" className="block text-sm font-semibold">Ceritakan tentang restoran anda</label>
                <p id="description-help" className="mt-1 text-sm text-[#1B1915]/70">
                  Tulis macam biasa, Bahasa Malaysia atau rojak pun boleh. Sebut nama kedai, menu dengan harga, nombor WhatsApp, alamat dan waktu buka.
                  Kami hanya guna maklumat yang anda beri.
                </p>
                <textarea
                  id="description" aria-describedby="description-help" required rows={9} maxLength={MAX_DESCRIPTION}
                  value={intake.description} onChange={e => setIntake({ ...intake, description: e.target.value })} placeholder={EXAMPLE}
                  className="mt-3 w-full resize-y border border-[#1B1915]/25 bg-white px-4 py-3 text-[15px] leading-relaxed placeholder:text-[#1B1915]/35 focus:border-[#1B1915] focus:outline-none focus:ring-2 focus:ring-[#9A3B12]/40"
                />
                <p className="mt-1 text-right text-xs tabular-nums text-[#1B1915]/55">{intake.description.length} / {MAX_DESCRIPTION}</p>
              </div>

              <div>
                <button type="button" onClick={() => setShowMore(v => !v)} aria-expanded={showMore}
                  className="text-sm font-medium underline underline-offset-4 hover:text-[#9A3B12]">
                  {showMore ? 'Sembunyikan butiran tambahan' : 'Isi butiran secara berasingan (pilihan)'}
                </button>
                {showMore && (
                  <div className="mt-4 grid gap-4">
                    {([
                      ['business_name', 'Nama restoran', 'Restoran Haji Ali Maju'],
                      ['whatsapp_number', 'Nombor WhatsApp untuk pesanan', '01X-XXX XXXX'],
                      ['location_address', 'Alamat', '12, Jalan Plumbum 7/101, 40000 Shah Alam'],
                      ['opening_hours', 'Waktu operasi', 'Setiap hari, 7 pagi - 11 malam'],
                    ] as const).map(([key, label, hint]) => (
                      <div key={key}>
                        <label htmlFor={key} className="block text-sm font-medium">{label}</label>
                        <input id={key} type={key === 'whatsapp_number' ? 'tel' : 'text'} value={intake[key] || ''} placeholder={hint} maxLength={200}
                          onChange={e => setIntake({ ...intake, [key]: e.target.value })}
                          className="mt-1 w-full border border-[#1B1915]/25 bg-white px-3 py-2.5 text-[15px] placeholder:text-[#1B1915]/35 focus:border-[#1B1915] focus:outline-none focus:ring-2 focus:ring-[#9A3B12]/40" />
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {phase === 'failed' && failure && (
                <p role="alert" className="flex gap-2 border border-[#B3261E]/40 bg-[#B3261E]/5 px-3 py-2.5 text-sm text-[#8C1D18]">
                  <AlertTriangle aria-hidden className="mt-0.5 h-4 w-4 flex-none" />{failure}
                </p>
              )}

              <button type="submit" disabled={!!problem}
                className="inline-flex min-h-[3rem] w-full items-center justify-center bg-[#1B1915] px-5 text-[15px] font-semibold text-[#F6F3EC] transition hover:bg-[#9A3B12] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#9A3B12] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[#1B1915]/35">
                Jana tiga konsep
              </button>
              {problem && intake.description.length > 0 && <p className="text-sm text-[#1B1915]/70">{problem}</p>}
            </form>
          )}

          {phase === 'running' && (
            <div aria-live="polite">
              <h2 className="text-base font-semibold">Sedang menyediakan konsep</h2>
              <p className="mt-1 text-sm text-[#1B1915]/70">Biasanya kurang daripada seminit. Langkah di bawah ialah kerja sebenar yang sedang berjalan.</p>
              <ol className="mt-5 space-y-0 border-l border-[#1B1915]/15">
                {states.map(({ key, state }) => {
                  const label = STAGE_LABELS[key as StageKey] || { title: key, detail: '' }
                  return (
                    <li key={key} className="relative py-3 pl-6">
                      <span aria-hidden className={`absolute -left-[9px] top-[1.05rem] grid h-[17px] w-[17px] place-items-center rounded-full border ${
                        state === 'done' ? 'border-[#1B1915] bg-[#1B1915] text-[#F6F3EC]' : state === 'active' ? 'border-[#9A3B12] bg-[#F6F3EC] text-[#9A3B12]' : 'border-[#1B1915]/25 bg-[#F6F3EC]'}`}>
                        {state === 'done' && <Check className="h-3 w-3" strokeWidth={3} />}
                        {state === 'active' && <Loader2 className="h-3 w-3 animate-spin motion-reduce:animate-none" />}
                      </span>
                      <p className={`text-sm font-semibold ${state === 'pending' ? 'text-[#1B1915]/45' : ''}`}>
                        {label.title}<span className="sr-only">{state === 'done' ? ' (selesai)' : state === 'active' ? ' (sedang berjalan)' : ' (belum mula)'}</span>
                      </p>
                      {state === 'active' && <p className="mt-0.5 text-sm text-[#1B1915]/70">{label.detail}</p>}
                    </li>
                  )
                })}
              </ol>
            </div>
          )}

          {phase === 'ready' && (
            <div>
              <h2 className="text-base font-semibold">Pilih satu konsep</h2>
              <p className="mt-1 text-sm text-[#1B1915]/70">
                {status?.result?.restaurant}: {status?.result?.menu_items || 0} item menu dibaca. Ketiga-tiga konsep guna maklumat yang sama, hanya reka bentuknya berbeza.
              </p>
              <div role="tablist" aria-label="Konsep" className="mt-4 grid gap-3">
                {concepts.map((concept, index) => {
                  const isActive = concept.version_id === activeId
                  const summary = checkSummary(concept.checks)
                  return (
                    <button key={concept.version_id} role="tab" aria-selected={isActive} aria-controls="preview-panel" onClick={() => setActiveId(concept.version_id)}
                      className={`border px-4 py-3.5 text-left transition focus:outline-none focus-visible:ring-2 focus-visible:ring-[#9A3B12] focus-visible:ring-offset-2 ${
                        isActive ? 'border-[#1B1915] bg-white shadow-[4px_4px_0_#1B1915]' : 'border-[#1B1915]/20 bg-white/50 hover:border-[#1B1915]/60'}`}>
                      <span className="flex items-baseline justify-between gap-3">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.16em] text-[#9A3B12]">Konsep {String.fromCharCode(65 + index)} · {concept.direction}</span>
                        {selectedId === concept.version_id && <span className="inline-flex items-center gap-1 text-xs font-semibold text-[#1F6B3A]"><Check className="h-3.5 w-3.5" />Dipilih</span>}
                      </span>
                      <span className="mt-1 block text-lg font-semibold leading-snug">{concept.name}</span>
                      <span className="mt-1 block text-sm leading-relaxed text-[#1B1915]/75">{concept.rationale}</span>
                      <span className={`mt-2 inline-block text-xs font-medium ${summary.tone === 'ok' ? 'text-[#1F6B3A]' : summary.tone === 'warn' ? 'text-[#7A5A00]' : 'text-[#8C1D18]'}`}>
                        {summary.text}{concept.source === 'fallback' ? ' · teks daripada penerangan anda' : ''}
                      </span>
                    </button>
                  )
                })}
              </div>

              <div className="mt-5 grid gap-3">
                <button type="button" onClick={choose} disabled={!active || selecting || selectedId === activeId}
                  className="inline-flex min-h-[3rem] items-center justify-center gap-2 bg-[#1B1915] px-5 text-[15px] font-semibold text-[#F6F3EC] transition hover:bg-[#9A3B12] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#9A3B12] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[#1B1915]/35">
                  {selecting && <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden />}
                  {selectedId === activeId ? 'Konsep ini telah dipilih' : active ? `Pilih "${active.name}"` : 'Pilih konsep'}
                </button>
                {selectedId && (
                  <p className="text-sm text-[#1B1915]/75">
                    Disimpan sebagai versi {concepts.find(c => c.version_id === selectedId)?.version_no}. Anda boleh tukar pilihan bila-bila masa; dua konsep lain kekal tersimpan.
                  </p>
                )}
                <button type="button" onClick={() => { setPhase('form'); setStatus(null) }}
                  className="justify-self-start text-sm font-medium underline underline-offset-4 hover:text-[#9A3B12]">
                  Ubah penerangan dan jana semula
                </button>
              </div>
            </div>
          )}
        </section>

        <section aria-label="Pratonton" className="min-w-0">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-sm font-semibold uppercase tracking-[0.14em] text-[#1B1915]/60">Pratonton</h2>
            <div role="group" aria-label="Saiz paparan" className="inline-flex border border-[#1B1915]/25 bg-white">
              {DEVICES.map(({ key, label, Icon }) => (
                <button key={key} type="button" aria-pressed={device === key} onClick={() => setDevice(key)}
                  className={`inline-flex min-h-[2.75rem] items-center gap-1.5 px-3 text-sm font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#9A3B12] ${
                    device === key ? 'bg-[#1B1915] text-[#F6F3EC]' : 'hover:bg-[#1B1915]/5'}`}>
                  <Icon className="h-4 w-4" aria-hidden /><span className="hidden sm:inline">{label}</span><span className="sr-only sm:hidden">{label}</span>
                </button>
              ))}
            </div>
          </div>

          <div ref={stageRef} id="preview-panel" role="tabpanel" className="mt-3 overflow-hidden border border-[#1B1915]/15 bg-[#E9E4D8]">
            {phase === 'ready' && active && previews[active.version_id] ? (
              <div className="mx-auto" style={{ width: Math.round(width * scale), height: Math.round(frameHeight * scale) }}>
                <iframe
                  key={`${active.version_id}-${device}`} title={`Pratonton ${active.name} (${device})`} srcDoc={previews[active.version_id]}
                  sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" referrerPolicy="no-referrer" loading="lazy"
                  style={{ width, height: frameHeight, border: 0, transform: `scale(${scale})`, transformOrigin: '0 0', background: '#fff' }}
                />
              </div>
            ) : (
              <div className="grid min-h-[22rem] place-items-center px-6 py-16 text-center">
                {phase === 'ready' && previewError ? (
                  <p role="alert" className="text-sm text-[#8C1D18]">{previewError}</p>
                ) : phase === 'running' || phase === 'ready' ? (
                  <p className="inline-flex items-center gap-2 text-sm text-[#1B1915]/70"><Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden />Menyediakan pratonton</p>
                ) : (
                  <div className="max-w-sm">
                    <p className="text-base font-semibold">Tiga reka bentuk, satu set maklumat</p>
                    <p className="mt-2 text-sm leading-relaxed text-[#1B1915]/70">
                      Selepas anda menulis penerangan, tiga konsep akan muncul di sini: satu ekspresif, satu editorial dan satu yang mengutamakan pesanan.
                      Harga, nombor dan alamat sentiasa datang daripada apa yang anda tulis.
                    </p>
                  </div>
                )}
              </div>
            )}
          </div>
          {phase === 'ready' && active && (
            <p className="mt-2 text-xs text-[#1B1915]/60">Pratonton sahaja. Tiada apa-apa diterbitkan sehingga anda menerbitkannya sendiri.</p>
          )}
        </section>
      </main>
    </div>
  )
}
