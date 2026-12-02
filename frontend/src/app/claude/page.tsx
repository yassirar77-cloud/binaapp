import type { Metadata } from 'next'
import Link from 'next/link'
import Image from 'next/image'

import CopyField from '@/components/landing/CopyField'
import LandingFooter from '@/components/landing/LandingFooter'
import {
  CLAUDE_CONNECTOR_URL,
  CLAUDE_EXAMPLE_PROMPT,
  CLAUDE_FAQS,
  CLAUDE_GUIDE_PATH,
  CLAUDE_STEPS,
} from '@/lib/landing/claudeConnector'

/**
 * /claude — how a merchant connects BinaApp to Claude and builds a site by
 * chatting. A server component, so the whole guide is in the HTML; only the
 * copy buttons are client-side.
 */

const TITLE = 'BinaApp dalam Claude: bina website kedai dengan bersembang'
const DESCRIPTION =
  'Sambungkan akaun BinaApp anda kepada Claude, kemudian minta Claude binakan dan terbitkan website kedai anda. Tiga langkah, guna pelan BinaApp yang sama.'

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: CLAUDE_GUIDE_PATH },
  openGraph: {
    type: 'website',
    siteName: 'BinaApp',
    locale: 'ms_MY',
    url: CLAUDE_GUIDE_PATH,
    title: TITLE,
    description: DESCRIPTION,
  },
  robots: { index: true, follow: true },
}

const CAN_DO = [
  'Semak pelan dan baki kuota anda',
  'Tanya soalan yang kurang sebelum menjana',
  'Semak nama subdomain (nama.binaapp.my)',
  'Jana draf website dan beri pautan pratonton',
  'Terbitkan website selepas anda setuju',
  'Tukar nombor WhatsApp website',
]

export default function ClaudeGuidePage() {
  const faqJsonLd = {
    '@context': 'https://schema.org',
    '@type': 'FAQPage',
    mainEntity: CLAUDE_FAQS.map((f) => ({
      '@type': 'Question',
      name: f.q,
      acceptedAnswer: { '@type': 'Answer', text: f.a },
    })),
  }

  return (
    <div className="min-h-screen bg-white">
      <script
        type="application/ld+json"
        // Content is our own static copy; "<" is escaped so it cannot close the tag.
        dangerouslySetInnerHTML={{ __html: JSON.stringify(faqJsonLd).replace(/</g, '\\u003c') }}
      />

      {/* Header */}
      <header className="sticky top-0 z-30 bg-ink-900/95 backdrop-blur border-b border-white/[.06]">
        <div className="max-w-[1100px] mx-auto px-5 sm:px-8 h-16 flex items-center justify-between gap-4">
          <Link href="/" className="flex items-center gap-2.5">
            <Image src="/brand/logo-mark.svg" alt="" width={28} height={28} className="rounded-lg" />
            <span className="font-geist font-bold text-lg text-white tracking-tight">
              bina<span className="text-brand-300">app</span>
            </span>
          </Link>
          <Link
            href="/register"
            className="font-geist font-bold text-sm text-ink-950 bg-volt-400 hover:bg-volt-300 px-4 py-2.5 rounded-lg transition-colors whitespace-nowrap"
          >
            Daftar BinaApp →
          </Link>
        </div>
      </header>

      <main>
        {/* Hero */}
        <section className="bg-gradient-to-b from-ink-900 via-brand-900 to-brand-800 text-white px-5 sm:px-8 py-16 sm:py-24">
          <div className="max-w-[820px] mx-auto">
            <div className="font-geist-mono text-[11px] tracking-[.12em] uppercase text-volt-400 font-medium mb-5">
              BinaApp dalam Claude · Baru
            </div>
            <h1 className="font-geist font-extrabold text-4xl sm:text-5xl leading-[1.05] tracking-[-0.04em] mb-6 text-balance">
              Bina website kedai anda dengan bersembang dengan Claude
            </h1>
            <p className="font-geist text-lg leading-relaxed text-ink-200 mb-8 max-w-[680px]">
              Sambungkan akaun BinaApp anda kepada Claude sekali sahaja. Selepas itu, ceritakan
              tentang kedai anda dan Claude akan binakan, tunjukkan pratonton, dan terbitkan
              website di nama.binaapp.my.
            </p>
            <p className="font-geist text-sm font-semibold text-ink-200 mb-2">
              Pautan BinaApp untuk Claude
            </p>
            <CopyField value={CLAUDE_CONNECTOR_URL} label="Salin pautan BinaApp" tone="dark" />
            <p className="mt-4 font-geist text-sm text-ink-200">
              Belum ada akaun BinaApp?{' '}
              <Link href="/register" className="underline underline-offset-2 text-white hover:text-volt-300">
                Daftar percuma dulu
              </Link>
              .
            </p>
          </div>
        </section>

        {/* Steps */}
        <section className="px-5 sm:px-8 py-16 sm:py-20">
          <div className="max-w-[820px] mx-auto">
            <h2 className="font-geist font-bold text-2xl sm:text-3xl tracking-[-0.03em] text-ink-900 mb-8">
              Tiga langkah
            </h2>
            <ol className="flex flex-col gap-6">
              {CLAUDE_STEPS.map((step, i) => (
                <li key={step.title} className="flex gap-4">
                  <span className="flex-none w-9 h-9 rounded-full bg-brand-500 text-white font-geist font-bold text-sm flex items-center justify-center">
                    {i + 1}
                  </span>
                  <div className="pt-1">
                    <h3 className="font-geist font-semibold text-lg text-ink-900 mb-1">{step.title}</h3>
                    <p className="font-geist text-base leading-relaxed text-ink-600">{step.body}</p>
                  </div>
                </li>
              ))}
            </ol>

            <h3 className="font-geist font-semibold text-lg text-ink-900 mt-12 mb-2">
              Contoh mesej untuk Claude
            </h3>
            <p className="font-geist text-base leading-relaxed text-ink-600 mb-3">
              Tukar butiran kepada kedai anda sendiri. Claude hanya guna maklumat yang anda beri.
            </p>
            <CopyField value={CLAUDE_EXAMPLE_PROMPT} label="Salin contoh mesej" multiline />
          </div>
        </section>

        {/* What Claude can do */}
        <section className="bg-ink-050 px-5 sm:px-8 py-16 sm:py-20">
          <div className="max-w-[820px] mx-auto">
            <h2 className="font-geist font-bold text-2xl sm:text-3xl tracking-[-0.03em] text-ink-900 mb-8">
              Apa yang Claude boleh buat untuk anda
            </h2>
            <ul className="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-3.5">
              {CAN_DO.map((item) => (
                <li key={item} className="font-geist text-base text-ink-700 flex items-start gap-2.5">
                  <svg
                    width="18"
                    height="18"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="#0F9D6B"
                    strokeWidth="2.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    className="flex-none mt-1"
                    aria-hidden="true"
                  >
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                  {item}
                </li>
              ))}
            </ul>
            <p className="font-geist text-sm leading-relaxed text-ink-500 mt-8">
              Menjana dan menerbitkan guna kuota pelan BinaApp anda, sama seperti di binaapp.my.
              Website hanya menjadi umum selepas anda sendiri setuju untuk terbitkan.
            </p>
          </div>
        </section>

        {/* FAQ */}
        <section className="px-5 sm:px-8 py-16 sm:py-20">
          <div className="max-w-[820px] mx-auto">
            <h2 className="font-geist font-bold text-2xl sm:text-3xl tracking-[-0.03em] text-ink-900 mb-8">
              Soalan lazim
            </h2>
            <div className="flex flex-col gap-7">
              {CLAUDE_FAQS.map((f) => (
                <div key={f.q}>
                  <h3 className="font-geist font-semibold text-lg text-ink-900 mb-2">{f.q}</h3>
                  <p className="font-geist text-base leading-relaxed text-ink-600">{f.a}</p>
                </div>
              ))}
            </div>
            <p className="font-geist text-sm text-ink-500 mt-12">
              Claude ialah produk Anthropic. BinaApp tidak bergabung dengan Anthropic.
            </p>
          </div>
        </section>
      </main>

      <LandingFooter />
    </div>
  )
}
