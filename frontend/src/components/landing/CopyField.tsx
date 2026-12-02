'use client'

import { useState } from 'react'

interface CopyFieldProps {
  value: string
  label: string
  /** 'dark' sits on an ink-900 surface, 'light' on white. */
  tone?: 'dark' | 'light'
  multiline?: boolean
}

/** A read-only value with a copy button. The value stays selectable, so it
 * can still be copied by hand where the clipboard API is unavailable. */
export default function CopyField({ value, label, tone = 'light', multiline = false }: CopyFieldProps) {
  const [copied, setCopied] = useState(false)

  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }

  const dark = tone === 'dark'
  return (
    <div
      className={`flex ${multiline ? 'flex-col sm:flex-row sm:items-start' : 'flex-col sm:flex-row sm:items-center'} gap-3 rounded-xl border p-3 ${
        dark ? 'bg-white/[.05] border-white/[.12]' : 'bg-ink-050 border-ink-200'
      }`}
    >
      <code
        className={`flex-1 min-w-0 font-geist-mono text-[13px] leading-relaxed select-all ${
          multiline ? 'whitespace-pre-wrap break-words' : 'break-all'
        } ${dark ? 'text-white' : 'text-ink-900'}`}
      >
        {value}
      </code>
      <button
        type="button"
        onClick={copy}
        aria-label={label}
        className={`flex-none font-geist font-semibold text-sm px-4 py-2.5 rounded-lg transition-colors ${
          dark
            ? 'bg-volt-400 text-ink-950 hover:bg-volt-300'
            : 'bg-ink-900 text-white hover:bg-ink-800'
        }`}
      >
        <span aria-live="polite">{copied ? 'Disalin ✓' : 'Salin'}</span>
      </button>
    </div>
  )
}
