'use client'

import Link from 'next/link'
import { FormEvent, useEffect, useState } from 'react'

import { aishaCheckout, getAishaPlans, resendAishaLink, type AishaPlanKey, type AishaPlans } from '@/lib/aisha'

const STEPS = [
  {
    title: 'Pelanggan imbas kod QR di meja',
    body: 'Setiap meja ada kod QR sendiri. Tiada aplikasi untuk dimuat turun oleh pelanggan.',
  },
  {
    title: 'Aisha ambil pesanan dengan suara',
    body: 'Pelanggan sebut pesanan dalam Bahasa Melayu, Inggeris atau campur. Aisha ulang semula pesanan sebelum ia dihantar.',
  },
  {
    title: 'Pesanan berbunyi di kaunter',
    body: 'Pesanan masuk ke aplikasi cashier dengan loceng dan nombor meja, sedia untuk dimasukkan ke POS anda.',
  },
]

const INCLUDED = [
  'Kod QR untuk setiap meja, sedia dicetak',
  'Aplikasi cashier Android (atau buka dalam pelayar)',
  'Menu dan harga restoran anda sendiri',
  'Tukar menu dan harga sendiri pada bila-bila masa',
  'Persediaan automatik melalui e-mel',
]

const rm = (value: number) => `RM${Number.isInteger(value) ? value : value.toFixed(2)}`

export default function AishaSalesClient() {
  const [plans, setPlans] = useState<AishaPlans | null>(null)
  const [plan, setPlan] = useState<AishaPlanKey>('monthly')
  const [form, setForm] = useState({ restaurant_name: '', table_count: '10', owner_name: '', email: '', phone: '' })
  const [consent, setConsent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [lostEmail, setLostEmail] = useState('')
  const [lostNote, setLostNote] = useState('')

  useEffect(() => {
    getAishaPlans()
      .then(setPlans)
      .catch(() => setPlans({ available: false, plans: [], max_tables: 90 }))
  }, [])

  const price = (key: AishaPlanKey) => plans?.plans.find((p) => p.key === key)?.price_rm
  const monthly = price('monthly')
  const yearly = price('yearly')
  const open = Boolean(plans?.available)
  const freeLeft = open ? plans?.free_trial?.left ?? 0 : 0
  const freeTotal = plans?.free_trial?.total ?? 0
  const free = freeLeft > 0
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value })

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    setError('')
    setBusy(true)
    try {
      const out = await aishaCheckout({
        ...form,
        table_count: parseInt(form.table_count, 10) || 0,
        plan: free ? 'monthly' : plan,
        consent,
        trial: free,
      })
      window.location.href = out.payment_url || out.setup_url
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Ada masalah. Sila cuba lagi.')
      setBusy(false)
      // The last free month may have just gone: show the form as it now stands.
      if (free) getAishaPlans().then(setPlans).catch(() => undefined)
    }
  }

  async function resend(e: FormEvent) {
    e.preventDefault()
    setLostNote('')
    try {
      await resendAishaLink(lostEmail)
      setLostNote('Jika alamat ini ada langganan Aisha, pautan tetapan telah dihantar ke e-mel itu.')
    } catch (err) {
      setLostNote(err instanceof Error ? err.message : 'Ada masalah. Sila cuba lagi.')
    }
  }

  const input =
    'w-full rounded-xl border border-ink-200 bg-white px-4 py-3 font-geist text-base text-ink-900 placeholder:text-ink-400 focus:border-brand-500 focus:outline-none'

  return (
    <main className="min-h-screen bg-white text-ink-900">
      <header className="bg-ink-900 text-white px-6 sm:px-8">
        <div className="max-w-[1100px] mx-auto flex items-center justify-between py-5">
          <Link href="/" className="font-geist font-bold text-lg tracking-[-0.02em]">
            BinaApp
          </Link>
          <a href="#langgan" className="font-geist font-semibold text-sm text-ink-950 bg-volt-400 hover:bg-volt-300 px-4 py-2 rounded-lg transition-colors">
            Langgan
          </a>
        </div>
        <div className="max-w-[1100px] mx-auto py-14 lg:py-20">
          <p className="font-geist-mono text-xs tracking-[.12em] uppercase text-volt-400 font-semibold mb-4">— Aisha Voice Order</p>
          <h1 className="font-geist font-bold text-4xl sm:text-5xl lg:text-[60px] leading-[1.04] tracking-[-0.04em] max-w-[760px] mb-6">
            Pelanggan order dengan suara. Pesanan terus sampai ke kaunter.
          </h1>
          <p className="font-geist text-lg leading-relaxed text-ink-300 max-w-[620px] mb-8">
            Aisha ialah pelayan suara untuk restoran anda. Pelanggan imbas kod QR di meja, sebut pesanan, dan pesanan itu berbunyi
            pada aplikasi cashier anda. Digunakan setiap hari di restoran mamak sebenar.
          </p>
          <a href="#langgan" className="inline-block font-geist font-bold text-base text-ink-950 bg-volt-400 hover:bg-volt-300 px-7 py-4 rounded-xl transition-colors">
            {free ? 'Cuba percuma 1 bulan →' : monthly ? `Langgan dari ${rm(monthly)} sebulan →` : 'Langgan sekarang →'}
          </a>
          {free && (
            <p className="font-geist text-sm text-volt-400 mt-4">
              Percuma 1 bulan untuk {freeTotal} restoran pertama. Baki {freeLeft} tempat.
            </p>
          )}
        </div>
      </header>

      <section className="px-6 sm:px-8 py-16">
        <div className="max-w-[1100px] mx-auto">
          <h2 className="font-geist font-bold text-2xl sm:text-3xl tracking-[-0.03em] mb-8">Cara ia berfungsi</h2>
          <ol className="grid grid-cols-1 md:grid-cols-3 gap-5">
            {STEPS.map((step, i) => (
              <li key={step.title} className="rounded-2xl border border-ink-200 p-6">
                <span className="flex w-9 h-9 rounded-full bg-brand-500 text-white font-geist font-bold text-sm items-center justify-center mb-4">
                  {i + 1}
                </span>
                <h3 className="font-geist font-semibold text-lg mb-2">{step.title}</h3>
                <p className="font-geist text-base leading-relaxed text-ink-600">{step.body}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section id="langgan" className="bg-ink-50 px-6 sm:px-8 py-16">
        <div className="max-w-[1100px] mx-auto grid grid-cols-1 lg:grid-cols-2 gap-10 lg:gap-16">
          <div>
            <h2 className="font-geist font-bold text-2xl sm:text-3xl tracking-[-0.03em] mb-4">
              {free ? 'Cuba Aisha percuma selama 1 bulan' : 'Langgan Aisha untuk restoran anda'}
            </h2>
            <p className="font-geist text-base leading-relaxed text-ink-600 mb-6">
              {free ? 'Selepas mendaftar' : 'Selepas bayaran'}, anda terima e-mel dengan pautan untuk hantar menu (ambil gambar menu atau taip). Sebaik menu disahkan,
              kod restoran, PIN staf, aplikasi cashier dan kod QR meja dihantar ke e-mel anda.
            </p>
            <ul className="flex flex-col gap-3 mb-6">
              {INCLUDED.map((line) => (
                <li key={line} className="flex gap-3 font-geist text-base text-ink-800">
                  <span className="text-brand-500 font-bold">✓</span>
                  {line}
                </li>
              ))}
            </ul>
            <p className="font-geist text-sm leading-relaxed text-ink-500">
              Satu langganan untuk satu restoran. Pesanan dimasukkan ke POS oleh cashier anda; Aisha tidak mengambil bayaran daripada
              pelanggan. Bayaran langganan melalui ToyyibPay (FPX). Tiada kontrak: langganan berhenti jika tidak disambung.
            </p>
          </div>

          <form onSubmit={submit} className="rounded-2xl bg-white border border-ink-200 p-6 sm:p-8 flex flex-col gap-4">
            {free && (
              <div className="rounded-xl border-2 border-brand-500 bg-brand-50 p-4">
                <span className="block font-geist text-sm text-ink-600">Percuma untuk {freeTotal} restoran pertama</span>
                <span className="block font-geist font-bold text-2xl tracking-[-0.03em]">RM0 untuk bulan pertama</span>
                <span className="block font-geist text-xs text-ink-600 mt-1">
                  Baki {freeLeft} tempat. Tiada bayaran sekarang dan tiada caj automatik.
                  {monthly ? ` Selepas sebulan, sambung dengan ${rm(monthly)} sebulan jika anda suka.` : ''}
                </span>
              </div>
            )}
            <div className={free ? 'hidden' : 'grid grid-cols-2 gap-3'} role="radiogroup" aria-label="Pelan">
              {(['monthly', 'yearly'] as AishaPlanKey[]).map((key) => {
                const value = price(key)
                const on = plan === key
                return (
                  <button
                    key={key}
                    type="button"
                    role="radio"
                    aria-checked={on}
                    onClick={() => setPlan(key)}
                    className={`rounded-xl border-2 p-4 text-left transition-colors ${on ? 'border-brand-500 bg-brand-50' : 'border-ink-200 bg-white'}`}
                  >
                    <span className="block font-geist text-sm text-ink-600">{key === 'monthly' ? 'Bulanan' : 'Tahunan'}</span>
                    <span className="block font-geist font-bold text-2xl tracking-[-0.03em]">{value ? rm(value) : '—'}</span>
                    <span className="block font-geist text-xs text-ink-500">
                      {key === 'monthly'
                        ? 'sebulan'
                        : monthly && yearly && monthly * 12 > yearly
                          ? `setahun, jimat ${rm(monthly * 12 - yearly)}`
                          : 'setahun'}
                    </span>
                  </button>
                )
              })}
            </div>

            <label className="font-geist text-sm font-medium text-ink-700">
              Nama restoran
              <input className={`${input} mt-1`} required maxLength={60} value={form.restaurant_name} onChange={set('restaurant_name')} placeholder="cth. Restoran Seri Pagi" />
            </label>
            <label className="font-geist text-sm font-medium text-ink-700">
              Bilangan meja
              <input className={`${input} mt-1`} required type="number" inputMode="numeric" min={1} max={plans?.max_tables || 90} value={form.table_count} onChange={set('table_count')} />
            </label>
            <label className="font-geist text-sm font-medium text-ink-700">
              Nama anda
              <input className={`${input} mt-1`} required maxLength={60} value={form.owner_name} onChange={set('owner_name')} autoComplete="name" />
            </label>
            <label className="font-geist text-sm font-medium text-ink-700">
              E-mel (semua arahan dihantar ke sini)
              <input className={`${input} mt-1`} required type="email" value={form.email} onChange={set('email')} autoComplete="email" placeholder="anda@contoh.com" />
            </label>
            <label className="font-geist text-sm font-medium text-ink-700">
              Nombor telefon
              <input className={`${input} mt-1`} required type="tel" inputMode="tel" value={form.phone} onChange={set('phone')} autoComplete="tel" placeholder="0123456789" />
            </label>

            <label className="flex gap-3 items-start font-geist text-sm text-ink-600">
              <input type="checkbox" className="mt-1 w-4 h-4" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
              <span>
                Saya setuju dengan{' '}
                <Link href="/terma-perkhidmatan" target="_blank" className="underline">Terma Perkhidmatan</Link> dan{' '}
                <Link href="/polisi-privasi" target="_blank" className="underline">Polisi Privasi</Link>.
              </span>
            </label>

            {error && <p role="alert" className="font-geist text-sm text-red-600">{error}</p>}
            {plans && !open && (
              <p className="font-geist text-sm text-ink-600 bg-ink-100 rounded-lg p-3">Langganan Aisha akan dibuka tidak lama lagi.</p>
            )}

            <button
              type="submit"
              disabled={busy || !open || !consent}
              className="font-geist font-bold text-base text-white bg-brand-500 hover:bg-brand-600 disabled:opacity-50 disabled:cursor-not-allowed px-6 py-4 rounded-xl transition-colors"
            >
              {free
                ? busy ? 'Mendaftar…' : 'Mula percuma 1 bulan'
                : busy ? 'Menyediakan bil…' : price(plan) ? `Bayar ${rm(price(plan) as number)} dengan FPX` : 'Bayar dengan FPX'}
            </button>
          </form>
        </div>
      </section>

      <section className="px-6 sm:px-8 py-12">
        <form onSubmit={resend} className="max-w-[560px] mx-auto flex flex-col gap-3">
          <h2 className="font-geist font-semibold text-lg">Sudah melanggan?</h2>
          <p className="font-geist text-sm text-ink-600">
            Hilang e-mel tetapan? Masukkan e-mel yang anda guna semasa melanggan dan kami hantar semula pautan tetapan restoran anda.
          </p>
          <div className="flex gap-2">
            <input className={input} required type="email" value={lostEmail} onChange={(e) => setLostEmail(e.target.value)} placeholder="anda@contoh.com" aria-label="E-mel langganan" />
            <button type="submit" className="flex-none font-geist font-semibold text-sm text-white bg-ink-900 hover:bg-ink-800 px-5 rounded-xl transition-colors">
              Hantar
            </button>
          </div>
          {lostNote && <p role="status" className="font-geist text-sm text-ink-700">{lostNote}</p>}
        </form>
      </section>
    </main>
  )
}
