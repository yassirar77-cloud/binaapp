'use client'

import Link from 'next/link'
import { ChangeEvent, useCallback, useEffect, useRef, useState } from 'react'

import {
  formatAishaDay,
  getAishaSetup,
  parseTypedMenu,
  readAishaMenuPhoto,
  renewAisha,
  saveAishaMenu,
  type AishaMenuRow,
  type AishaPlanKey,
  type AishaSetup,
} from '@/lib/aisha'

const rm = (value: number) => `RM${Number.isInteger(value) ? value : value.toFixed(2)}`
const card = 'rounded-2xl bg-white border border-ink-200 p-6 sm:p-8'
const primary =
  'font-geist font-bold text-base text-white bg-brand-500 hover:bg-brand-600 disabled:opacity-50 disabled:cursor-not-allowed px-6 py-3.5 rounded-xl transition-colors'
const secondary =
  'font-geist font-semibold text-sm text-ink-800 bg-ink-100 hover:bg-ink-200 disabled:opacity-50 px-4 py-2.5 rounded-lg transition-colors'
const cell = 'w-full rounded-lg border border-ink-200 bg-white px-3 py-2 font-geist text-base text-ink-900 focus:border-brand-500 focus:outline-none'

export default function AishaSetupClient({ token }: { token: string }) {
  const [setup, setSetup] = useState<AishaSetup | null>(null)
  const [loadError, setLoadError] = useState('')
  const [rows, setRows] = useState<AishaMenuRow[]>([])
  const [editing, setEditing] = useState(false)
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [wantRenew, setWantRenew] = useState(false)
  const loadedRows = useRef(false)

  const load = useCallback(async () => {
    try {
      const data = await getAishaSetup(token)
      setSetup(data)
      setLoadError('')
      if (!loadedRows.current && data.items.length) {
        loadedRows.current = true
        setRows(data.items.map((i) => ({ name: i.name, price: String(i.price), category: i.category })))
      }
      return data
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'Ada masalah sambungan.')
      return null
    }
  }, [token])

  useEffect(() => {
    setWantRenew(new URLSearchParams(window.location.search).get('renew') === '1')
    load()
  }, [load])

  // Waiting for ToyyibPay's confirmation, or for the restaurant to be made: ask again every few seconds.
  const waiting = setup?.status === 'awaiting_payment' || setup?.status === 'paid'
  useEffect(() => {
    if (!waiting) return
    const timer = setInterval(load, 5000)
    return () => clearInterval(timer)
  }, [waiting, load])

  const setRow = (index: number, key: 'name' | 'price', value: string) =>
    setRows(rows.map((row, i) => (i === index ? { ...row, [key]: value } : row)))

  async function onPhoto(e: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(e.target.files || [])
    e.target.value = ''
    if (!files.length) return
    setError('')
    setNotice('')
    setBusy('photo')
    try {
      let added = 0
      let unreadable = false
      const next = [...rows]
      for (const file of files.slice(0, 6)) {
        const out = await readAishaMenuPhoto(token, file)
        if (!out.available) unreadable = true
        for (const item of out.items) {
          if (!next.some((row) => row.name.trim().toLowerCase() === item.name.trim().toLowerCase())) {
            next.push({ name: item.name, price: item.price || '', category: item.category })
            added += 1
          }
        }
      }
      setRows(next)
      setEditing(true)
      if (added) setNotice(`${added} item dibaca daripada gambar. Semak nama dan harga sebelum sahkan.`)
      else setError(unreadable ? 'Gambar tidak dapat dibaca sekarang. Sila taip menu.' : 'Tiada item menu dijumpai dalam gambar. Cuba gambar yang lebih jelas, atau taip menu.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Gambar tidak dapat dibaca.')
    } finally {
      setBusy('')
    }
  }

  function addTyped() {
    const parsed = parseTypedMenu(typed)
    if (!parsed.length) {
      setError('Taip satu item setiap baris dengan harga di hujung. Contoh: Nasi Lemak 5.50')
      return
    }
    setError('')
    const next = [...rows]
    for (const item of parsed) {
      if (!next.some((row) => row.name.trim().toLowerCase() === item.name.toLowerCase())) next.push(item)
    }
    setRows(next)
    setTyped('')
    setEditing(true)
  }

  async function confirmMenu() {
    const complete = rows.filter((row) => row.name.trim() && String(row.price).trim())
    if (!complete.length) {
      setError('Tambah sekurang-kurangnya satu item dengan nama dan harga.')
      return
    }
    setError('')
    setNotice('')
    setBusy('save')
    try {
      const out = await saveAishaMenu(token, complete)
      loadedRows.current = false
      const data = await load()
      setEditing(false)
      setNotice(
        data?.status === 'live'
          ? `Menu disimpan (${out.count} item). Aisha kini menggunakan menu ini.`
          : `Menu disimpan (${out.count} item).`,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Menu tidak dapat disimpan.')
    } finally {
      setBusy('')
    }
  }

  async function pay(plan: AishaPlanKey) {
    setError('')
    setBusy('pay')
    try {
      const out = await renewAisha(token, plan)
      window.location.href = out.payment_url
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Bil tidak dapat dibuat.')
      setBusy('')
    }
  }

  const shell = (children: React.ReactNode) => (
    <main className="min-h-screen bg-ink-50 text-ink-900 px-4 sm:px-6 py-8 sm:py-12">
      <div className="max-w-[760px] mx-auto flex flex-col gap-5">
        <div className="flex items-center justify-between">
          <Link href="/aisha" className="font-geist font-bold text-lg tracking-[-0.02em]">
            Aisha Voice Order
          </Link>
          <span className="font-geist text-sm text-ink-500">oleh BinaApp</span>
        </div>
        {children}
      </div>
    </main>
  )

  if (!setup) {
    return shell(
      <div className={card}>
        <p className="font-geist text-base text-ink-700">{loadError || 'Memuatkan…'}</p>
      </div>,
    )
  }

  const live = setup.status === 'live'
  const menuOpen = setup.status === 'awaiting_menu' || live
  const showEditor = setup.status === 'awaiting_menu' || editing
  const today = new Date(Date.now() + 8 * 3600 * 1000).toISOString().slice(0, 10)
  const expired = Boolean(setup.paid_until && setup.paid_until < today)

  const payBox = (title: string, text: string) => (
    <div className={card}>
      <h2 className="font-geist font-bold text-xl mb-2">{title}</h2>
      <p className="font-geist text-base text-ink-600 mb-5">{text}</p>
      <div className="flex flex-wrap gap-3">
        <button className={primary} disabled={busy === 'pay'} onClick={() => pay('monthly')}>
          Bulanan {rm(setup.prices.monthly)}
        </button>
        <button className={primary} disabled={busy === 'pay'} onClick={() => pay('yearly')}>
          Tahunan {rm(setup.prices.yearly)}
        </button>
      </div>
    </div>
  )

  return shell(
    <>
      <div className={card}>
        <h1 className="font-geist font-bold text-2xl sm:text-3xl tracking-[-0.03em] mb-2">{setup.restaurant_name}</h1>
        <p className="font-geist text-base text-ink-600">
          {setup.table_count} meja
          {setup.paid_until ? ` · langganan ${expired ? 'tamat pada' : 'aktif hingga'} ${formatAishaDay(setup.paid_until)}` : ''}
        </p>
      </div>

      {error && <p role="alert" className="font-geist text-sm text-red-700 bg-red-50 border border-red-200 rounded-xl p-4">{error}</p>}
      {notice && <p role="status" className="font-geist text-sm text-ink-800 bg-volt-100 border border-volt-300 rounded-xl p-4">{notice}</p>}

      {setup.status === 'awaiting_payment' && (
        <>
          <div className={card}>
            <h2 className="font-geist font-bold text-xl mb-2">Menunggu pengesahan bayaran</h2>
            <p className="font-geist text-base text-ink-600">
              Jika anda baru sahaja membayar, halaman ini akan bertukar sendiri sebentar lagi. Anda juga akan menerima e-mel.
            </p>
          </div>
          {payBox('Belum bayar?', 'Pilih pelan untuk membuat bil ToyyibPay (FPX) yang baru.')}
        </>
      )}

      {setup.status === 'paid' && (
        <div className={card}>
          <h2 className="font-geist font-bold text-xl mb-2">Bayaran diterima</h2>
          <p className="font-geist text-base text-ink-600">Restoran anda sedang disediakan. Halaman ini akan bertukar sendiri sebentar lagi.</p>
        </div>
      )}

      {live && setup.shop && !editing && (
        <div className={card}>
          <h2 className="font-geist font-bold text-xl mb-4">{expired && !setup.shop.active ? 'Pesanan suara sedang berhenti' : 'Aisha sudah sedia'}</h2>
          <dl className="grid grid-cols-2 gap-4 mb-6">
            <div>
              <dt className="font-geist text-sm text-ink-500">Kod restoran</dt>
              <dd className="font-geist-mono font-bold text-2xl">{setup.shop.code}</dd>
            </div>
            <div>
              <dt className="font-geist text-sm text-ink-500">PIN staf</dt>
              <dd className="font-geist-mono font-bold text-2xl">{setup.shop.pin}</dd>
            </div>
          </dl>
          <ol className="flex flex-col gap-4 font-geist text-base text-ink-800 list-decimal pl-5">
            <li>
              Pasang aplikasi <b>Aisha Cashier</b> pada tablet atau telefon Android di kaunter, masukkan kod restoran, kemudian PIN
              staf. Aplikasi ini berbunyi walaupun aplikasi lain sedang dibuka.
              <div className="flex flex-wrap gap-2 mt-2">
                <a className={primary} href={setup.shop.links.apk} rel="noreferrer">Muat turun Aisha Cashier (Android)</a>
              </div>
              <p className="font-geist text-sm text-ink-500 mt-3">
                iPhone, iPad atau komputer (atau jika mahu ikon bernama {setup.restaurant_name}):{' '}
                <a className="underline" href={setup.shop.links.install || setup.shop.links.cashier} target="_blank" rel="noreferrer">
                  buka skrin cashier
                </a>{' '}
                dalam Chrome atau Safari dan tekan <b>Pasang app</b>.
              </p>
            </li>
            <li>
              Cetak kod QR dan tampal satu pada setiap meja.
              <div className="mt-2">
                <a className={secondary} href={setup.shop.links.qr_sheet} target="_blank" rel="noreferrer">Buka halaman kod QR</a>
              </div>
            </li>
            <li>Cuba sendiri: imbas kod QR meja dengan telefon, sebut pesanan, dan sahkan.</li>
          </ol>
        </div>
      )}

      {menuOpen && (
        <div className={card}>
          <div className="flex items-start justify-between gap-4 mb-2">
            <h2 className="font-geist font-bold text-xl">{live ? `Menu (${setup.items.length} item)` : 'Hantar menu anda'}</h2>
            {live && !editing && (
              <button className={secondary} onClick={() => setEditing(true)}>Tukar menu / harga</button>
            )}
          </div>

          {!showEditor && (
            <ul className="font-geist text-base text-ink-700 columns-1 sm:columns-2 gap-8">
              {setup.items.map((item) => (
                <li key={item.name} className="flex justify-between gap-3 py-1 break-inside-avoid">
                  <span>{item.name}</span>
                  <span className="text-ink-500">{Number(item.price).toFixed(2)}</span>
                </li>
              ))}
            </ul>
          )}

          {showEditor && (
            <>
              <p className="font-geist text-base text-ink-600 mb-5">
                Ambil gambar menu atau taip. Semak setiap nama dan harga: inilah yang Aisha tawarkan kepada pelanggan dan harga yang dikira.
              </p>
              <div className="flex flex-wrap gap-3 mb-5">
                <label className={`${secondary} cursor-pointer ${busy === 'photo' ? 'opacity-50 pointer-events-none' : ''}`}>
                  {busy === 'photo' ? 'Membaca gambar…' : '📷 Baca daripada gambar menu'}
                  <input type="file" accept="image/jpeg,image/png,image/webp" multiple className="hidden" onChange={onPhoto} disabled={busy === 'photo'} />
                </label>
                <button className={secondary} onClick={() => setRows([...rows, { name: '', price: '' }])}>+ Tambah satu item</button>
              </div>

              <details className="mb-5">
                <summary className="font-geist text-sm font-semibold text-ink-700 cursor-pointer">Atau taip / tampal senarai menu</summary>
                <textarea
                  className={`${cell} mt-2 min-h-[120px]`}
                  value={typed}
                  onChange={(e) => setTyped(e.target.value)}
                  placeholder={'Nasi Lemak 5.50\nMee Goreng 7.00\nTeh Tarik 2.50'}
                />
                <button className={`${secondary} mt-2`} onClick={addTyped}>Masukkan ke senarai</button>
              </details>

              {rows.length > 0 && (
                <div className="flex flex-col gap-2 mb-5">
                  <div className="grid grid-cols-[1fr_110px_40px] gap-2 font-geist text-xs uppercase tracking-wide text-ink-500">
                    <span>Nama item</span>
                    <span>Harga (RM)</span>
                    <span />
                  </div>
                  {rows.map((row, i) => (
                    <div key={i} className="grid grid-cols-[1fr_110px_40px] gap-2">
                      <input className={cell} value={row.name} maxLength={60} aria-label={`Nama item ${i + 1}`} onChange={(e) => setRow(i, 'name', e.target.value)} />
                      <input className={cell} value={row.price} inputMode="decimal" aria-label={`Harga item ${i + 1}`} onChange={(e) => setRow(i, 'price', e.target.value)} />
                      <button className="font-geist text-ink-500 hover:text-red-600" aria-label={`Buang item ${i + 1}`} onClick={() => setRows(rows.filter((_, j) => j !== i))}>
                        ✕
                      </button>
                    </div>
                  ))}
                </div>
              )}

              <div className="flex flex-wrap gap-3">
                <button className={primary} disabled={busy === 'save' || !rows.length} onClick={confirmMenu}>
                  {busy === 'save' ? 'Menyimpan…' : live ? 'Simpan menu' : 'Sahkan menu dan hidupkan Aisha'}
                </button>
                {live && (
                  <button
                    className={secondary}
                    onClick={() => {
                      setEditing(false)
                      setRows(setup.items.map((i) => ({ name: i.name, price: String(i.price), category: i.category })))
                    }}
                  >
                    Batal
                  </button>
                )}
              </div>
            </>
          )}
        </div>
      )}

      {menuOpen &&
        (wantRenew || expired
          ? payBox(
              'Sambung langganan',
              expired
                ? 'Langganan telah tamat. Selepas bayaran, pesanan suara disambung semula dengan kod QR dan menu yang sama.'
                : 'Bayaran awal tidak merugikan anda: tempoh baru ditambah selepas tarikh tamat semasa.',
            )
          : (
            <div className="text-center">
              <button className="font-geist text-sm text-ink-500 underline" onClick={() => setWantRenew(true)}>Sambung langganan awal</button>
            </div>
          ))}
    </>,
  )
}
