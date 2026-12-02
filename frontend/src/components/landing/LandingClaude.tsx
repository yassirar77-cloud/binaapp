import Link from 'next/link'

import { CLAUDE_GUIDE_PATH, CLAUDE_STEPS } from '@/lib/landing/claudeConnector'

/**
 * Home page section: BinaApp can be used from inside Claude.
 *
 * Deliberately below the showcase and never the headline: most merchants
 * build on binaapp.my, and this is an extra way in for those who already
 * chat with Claude. The full steps live on /claude.
 */
export default function LandingClaude() {
  return (
    <section id="claude" className="bg-ink-900 text-white py-20 lg:py-24 px-8">
      <div className="max-w-[1200px] mx-auto grid grid-cols-1 lg:grid-cols-2 gap-12 lg:gap-16 items-center">

        <div>
          <div className="flex items-center gap-3 mb-4">
            <span className="font-geist-mono text-xs tracking-[.12em] uppercase text-volt-400 font-semibold">
              — BinaApp dalam Claude
            </span>
            <span className="bg-volt-400 text-ink-950 font-geist-mono font-bold text-[11px] px-2.5 py-0.5 rounded-full tracking-[.08em]">
              BARU
            </span>
          </div>
          <h2 className="font-geist font-bold text-3xl sm:text-4xl lg:text-[48px] leading-[1.05] tracking-[-0.04em] mb-5">
            Sembang dengan Claude.<br />
            Website kedai siap.
          </h2>
          <p className="font-geist text-lg leading-relaxed text-ink-300 mb-8 max-w-[520px]">
            Sudah guna Claude? Sambungkan akaun BinaApp anda sekali, kemudian minta Claude
            binakan dan terbitkan website kedai anda. Guna pelan BinaApp yang sama.
          </p>
          <Link
            href={CLAUDE_GUIDE_PATH}
            className="inline-block font-geist font-bold text-base text-ink-950 bg-volt-400 hover:bg-volt-300 px-7 py-4 rounded-xl transition-colors"
          >
            Lihat cara sambung →
          </Link>
        </div>

        <ol className="flex flex-col gap-4">
          {CLAUDE_STEPS.map((step, i) => (
            <li
              key={step.title}
              className="flex gap-4 bg-white/[.04] border border-white/[.08] rounded-2xl p-5"
            >
              <span className="flex-none w-9 h-9 rounded-full bg-brand-500 text-white font-geist font-bold text-sm flex items-center justify-center">
                {i + 1}
              </span>
              <div>
                <h3 className="font-geist font-semibold text-lg text-white mb-1">{step.title}</h3>
                <p className="font-geist text-[15px] leading-relaxed text-ink-300">{step.body}</p>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  )
}
