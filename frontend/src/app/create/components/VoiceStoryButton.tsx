'use client'

import { useEffect, useRef, useState } from 'react'
import toast from 'react-hot-toast'
import { DIRECT_BACKEND_URL } from '@/lib/env'
import {
  VOICE_MAX_SECONDS, VOICE_MIN_MS, formatElapsed, micErrorKey, pickRecorderMime,
  transcribeErrorKey, voiceFileName, voiceMessage, type VoiceLang, type VoiceMessageKey,
} from '@/lib/voiceStory'

type Props = {
  language: VoiceLang
  signedIn: boolean
  getToken: () => Promise<string | null>
  /** Receives the spoken text; returns true when part of it did not fit. */
  onText: (text: string) => boolean
}

type Phase = 'idle' | 'recording' | 'sending'

/** "Cakap je": record a description of the shop and get it back as text. */
export default function VoiceStoryButton({ language, signedIn, getToken, onText }: Props) {
  const [phase, setPhase] = useState<Phase>('idle')
  const [elapsed, setElapsed] = useState(0)
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const chunks = useRef<Blob[]>([])
  const startedAt = useRef(0)
  const timer = useRef<ReturnType<typeof setInterval> | null>(null)
  const alive = useRef(true)

  const say = (key: VoiceMessageKey) => voiceMessage(language, key)
  const fail = (key: VoiceMessageKey) => toast.error(say(key), { id: 'voice-story' })

  const release = () => {
    if (timer.current) { clearInterval(timer.current); timer.current = null }
    stream.current?.getTracks().forEach((t) => t.stop())
    stream.current = null
    recorder.current = null
  }

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      try { recorder.current?.stop() } catch { /* already stopped */ }
      release()
    }
  }, [])

  const send = async (blob: Blob, mime: string) => {
    setPhase('sending')
    try {
      const token = await getToken()
      if (!token) { fail('signIn'); return }
      const form = new FormData()
      form.append('audio', blob, voiceFileName(mime))
      const res = await fetch(`${DIRECT_BACKEND_URL}/api/voice/transcribe`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      })
      const body = await res.json().catch(() => null)
      if (!alive.current) return
      const problem = transcribeErrorKey(res.status, body)
      if (problem) { fail(problem); return }
      const truncated = onText(body.text)
      if (truncated) toast(say('truncated'), { id: 'voice-story', icon: '✂️' })
      else toast.success(say('added'), { id: 'voice-story' })
    } catch {
      if (alive.current) fail('failed')
    } finally {
      if (alive.current) setPhase('idle')
    }
  }

  const start = async () => {
    if (!signedIn) { fail('signIn'); return }
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      fail('unsupported'); return
    }
    let media: MediaStream
    try {
      media = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (err) {
      fail(micErrorKey((err as { name?: string } | null)?.name)); return
    }
    if (!alive.current) { media.getTracks().forEach((t) => t.stop()); return }
    const mime = pickRecorderMime((m) => MediaRecorder.isTypeSupported(m))
    let rec: MediaRecorder
    try {
      rec = new MediaRecorder(media, mime ? { mimeType: mime, audioBitsPerSecond: 32000 } : undefined)
    } catch {
      media.getTracks().forEach((t) => t.stop())
      fail('unsupported'); return
    }
    stream.current = media
    recorder.current = rec
    chunks.current = []
    rec.ondataavailable = (e) => { if (e.data && e.data.size > 0) chunks.current.push(e.data) }
    rec.onstop = () => {
      const type = rec.mimeType || mime || 'audio/webm'
      const length = Date.now() - startedAt.current
      const blob = new Blob(chunks.current, { type })
      chunks.current = []
      release()
      if (!alive.current) return
      if (length < VOICE_MIN_MS || blob.size === 0) { setPhase('idle'); fail('tooShort'); return }
      void send(blob, type)
    }
    startedAt.current = Date.now()
    setElapsed(0)
    setPhase('recording')
    rec.start()
    timer.current = setInterval(() => {
      const seconds = (Date.now() - startedAt.current) / 1000
      setElapsed(seconds)
      if (seconds >= VOICE_MAX_SECONDS) stop()
    }, 250)
  }

  const stop = () => {
    if (timer.current) { clearInterval(timer.current); timer.current = null }
    try { recorder.current?.stop() } catch { release(); setPhase('idle') }
  }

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
