'use client'

import { previewBannerText, type Lang } from '@/lib/earlyPreview'

/* The page while its pictures are still being drawn: real layout and
   real words, tidy placeholders for the pictures. To look at only: there
   is no Publish here, and the server refuses to publish a page that
   still carries a placeholder. */
export default function EarlyPreview({
  html,
  imagesPending,
  progress,
  language,
}: {
  html: string
  imagesPending: number
  progress: number
  language: Lang
}) {
  const text = previewBannerText(language, imagesPending)
  const pct = Math.max(0, Math.min(100, Math.round(progress)))
  return (
    <div data-testid="early-preview" style={{ position: 'relative', zIndex: 1, width: '100%', maxWidth: 460, display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div role="status" aria-live="polite" style={{ padding: '12px 14px', borderRadius: 14, background: 'rgba(107,92,255,.12)', border: '1px solid rgba(107,92,255,.35)' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <strong style={{ fontSize: 14, color: '#F5F5FA' }}>{text.title}</strong>
          <span style={{ fontSize: 12, color: '#B9B4FF', fontVariantNumeric: 'tabular-nums' }}>{pct}%</span>
        </div>
        <p style={{ fontSize: 13, lineHeight: 1.45, color: '#C9C9D6', margin: '6px 0 8px' }}>{text.body}</p>
        <div aria-hidden style={{ height: 4, borderRadius: 4, background: 'rgba(255,255,255,.1)', overflow: 'hidden' }}>
          <div style={{ width: `${pct}%`, height: '100%', background: 'linear-gradient(90deg, #6B5CFF, #9D8CFF)', transition: 'width .6s ease' }} />
        </div>
      </div>
      <div style={{ borderRadius: 18, overflow: 'hidden', border: '1px solid rgba(255,255,255,.12)', background: '#fff', height: 'min(68vh, 640px)' }}>
        <iframe
          srcDoc={html}
          title={text.title}
          // Same as the finished preview on this page: the page is shown,
          // its scripts do not run. (With scripts on and no origin, the
          // site's own script failed on localStorage, and a browser
          // emulating a phone drew the frame at half width.)
          sandbox="allow-same-origin"
          style={{ width: '100%', height: '100%', border: 0, display: 'block' }}
        />
      </div>
    </div>
  )
}
