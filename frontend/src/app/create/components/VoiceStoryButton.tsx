'use client'

import toast from 'react-hot-toast'
import { useVoiceToText } from '@/hooks/useVoiceToText'
import { VOICE_MAX_SECONDS, formatElapsed, voiceMessage, type VoiceLang, type VoiceMessageKey } from '@/lib/voiceStory'

type Props = {
  language: VoiceLang
  signedIn: boolean
  getToken: () => Promise<string | null>
  /** Receives the spoken text; returns true when part of it did not fit. */
  onText: (text: string) => boolean
}

/** "Cakap je": record a description of the shop and get it back as text. */
export default function VoiceStoryButton({ language, signedIn, getToken, onText }: Props) {
  const say = (key: VoiceMessageKey) => voiceMessage(language, key)
  const { phase, elapsed, start, stop } = useVoiceToText({
    language,
    signedIn,
    getToken,
    onText: (text) => {
      if (onText(text)) toast(say('truncated'), { id: 'voice-story', icon: '✂️' })
      else toast.success(say('added'), { id: 'voice-story' })
    },
  })

  const recording = phase === 'recording'
  return (
    <div className={'cr-voice' + (recording ? ' recording' : '')} data-testid="voice-story">
      <button
        type="button"
        className="cr-voice-btn"
        aria-pressed={recording}
        disabled={phase === 'sending'}
        onClick={recording ? stop : start}
      >
        <span className="cr-voice-dot" aria-hidden="true">{recording ? '■' : phase === 'sending' ? '…' : '🎤'}</span>
        {recording ? `${say('stop')} · ${formatElapsed(elapsed)}` : phase === 'sending' ? say('sending') : say('idle')}
      </button>
      <span className="cr-voice-hint" aria-live="polite">
        {recording
          ? `${formatElapsed(elapsed)} / ${formatElapsed(VOICE_MAX_SECONDS)}`
          : <>{say('hint')} <span className="cr-voice-privacy">{say('privacy')}</span></>}
      </span>
    </div>
  )
}
