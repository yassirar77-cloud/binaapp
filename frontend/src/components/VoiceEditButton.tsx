'use client'

import { useVoiceToText } from '@/hooks/useVoiceToText'
import { VOICE_MAX_SECONDS, formatElapsed, voiceMessage, type VoiceMessageKey } from '@/lib/voiceStory'

type Props = {
  /** True while the editor is already applying a change. */
  busy: boolean
  getToken: () => Promise<string | null>
  /** Receives what the merchant said, as text. */
  onText: (text: string) => void
}

/** "Cakap untuk ubah": the merchant says what to change on their site. */
export default function VoiceEditButton({ busy, getToken, onText }: Props) {
  const say = (key: VoiceMessageKey) => voiceMessage('ms', key)
  // The editor only opens for a signed-in merchant; a missing token is
  // reported by the hook when the recording is sent.
  const { phase, elapsed, start, stop } = useVoiceToText({ language: 'ms', signedIn: true, getToken, onText })

  const recording = phase === 'recording'
  const sending = phase === 'sending'
  return (
    <div className="flex flex-wrap items-center gap-3" data-testid="voice-edit">
      <button
        type="button"
        aria-pressed={recording}
        disabled={sending || (busy && !recording)}
        onClick={recording ? stop : start}
        className={[
          'inline-flex items-center gap-2 min-h-[44px] px-5 py-2.5 rounded-full text-sm font-semibold transition-colors',
          'focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-indigo-500',
          'disabled:opacity-50 disabled:cursor-not-allowed',
          recording ? 'bg-red-600 text-white hover:bg-red-700' : 'bg-gray-900 text-white hover:bg-gray-800',
        ].join(' ')}
      >
        <span aria-hidden="true" className={recording ? 'animate-pulse motion-reduce:animate-none' : ''}>
          {recording ? '■' : sending ? '…' : '🎤'}
        </span>
        {recording ? `${say('stop')} · ${formatElapsed(elapsed)}` : sending ? say('sending') : say('editIdle')}
      </button>
      <span className="flex-1 min-w-[180px] text-xs text-gray-500 leading-relaxed" aria-live="polite">
        {recording
          ? `${say('editListening')} (${formatElapsed(elapsed)} / ${formatElapsed(VOICE_MAX_SECONDS)})`
          : <>{say('editHint')} <span className="text-gray-400">{say('privacy')}</span></>}
      </span>
    </div>
  )
}
