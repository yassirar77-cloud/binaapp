import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import {
  VOICE_MAX_SECONDS, appendTranscript, formatElapsed, micErrorKey, pickRecorderMime,
  tidySpokenInstruction, transcribeErrorKey, voiceEditRoute, voiceFileName, voiceMessage,
} from './voiceStory'

describe('pickRecorderMime', () => {
  it('prefers webm/opus where the browser has it', () => {
    expect(pickRecorderMime(() => true)).toBe('audio/webm;codecs=opus')
  })
  it('falls back to mp4 on iPhone Safari', () => {
    expect(pickRecorderMime((m) => m === 'audio/mp4')).toBe('audio/mp4')
  })
  it('lets the browser choose when nothing is reported, or the check throws', () => {
    expect(pickRecorderMime(() => false)).toBe('')
    expect(pickRecorderMime(() => { throw new Error('old browser') })).toBe('')
  })
})

describe('voiceFileName', () => {
  it('names the upload after its container', () => {
    expect(voiceFileName('audio/webm;codecs=opus')).toBe('cerita.webm')
    expect(voiceFileName('audio/mp4')).toBe('cerita.m4a')
    expect(voiceFileName('audio/ogg;codecs=opus')).toBe('cerita.ogg')
    expect(voiceFileName('')).toBe('cerita.webm')
  })
})

describe('formatElapsed', () => {
  it('shows minutes and padded seconds', () => {
    expect(formatElapsed(0)).toBe('0:00')
    expect(formatElapsed(9.9)).toBe('0:09')
    expect(formatElapsed(VOICE_MAX_SECONDS)).toBe('2:00')
    expect(formatElapsed(-3)).toBe('0:00')
  })
})

describe('appendTranscript', () => {
  it('starts an empty story with the spoken text', () => {
    expect(appendTranscript('', '  Kedai  saya di\nShah Alam. ', 5000)).toEqual({ text: 'Kedai saya di Shah Alam.', truncated: false })
  })
  it('adds after what was typed, with a full stop only when one is missing', () => {
    expect(appendTranscript('Warung Kak Ani', 'Buka 7 pagi.', 5000).text).toBe('Warung Kak Ani. Buka 7 pagi.')
    expect(appendTranscript('Warung Kak Ani.  ', 'Buka 7 pagi.', 5000).text).toBe('Warung Kak Ani. Buka 7 pagi.')
  })
  it('keeps the story as it was when nothing was heard', () => {
    expect(appendTranscript('Sedia ada', '   ', 5000)).toEqual({ text: 'Sedia ada', truncated: false })
  })
  it('never passes the field limit, and says so', () => {
    const out = appendTranscript('a'.repeat(10), 'b'.repeat(20), 15)
    expect(out.text).toHaveLength(15)
    expect(out.truncated).toBe(true)
  })
})

describe('messages', () => {
  it('answers in Malay by default and in English when asked', () => {
    expect(voiceMessage('ms', 'idle')).toBe('Cakap je')
    expect(voiceMessage('en', 'idle')).toBe('Just talk')
  })
  it('maps microphone failures', () => {
    expect(micErrorKey('NotAllowedError')).toBe('denied')
    expect(micErrorKey('NotFoundError')).toBe('noMic')
    expect(micErrorKey(undefined)).toBe('unsupported')
  })
  it('maps the endpoint answers', () => {
    expect(transcribeErrorKey(200, { success: true, available: true, text: 'Kedai saya' })).toBeNull()
    expect(transcribeErrorKey(200, { success: true, available: true, text: ' ' })).toBe('empty')
    expect(transcribeErrorKey(200, { success: true, available: false, text: '' })).toBe('unavailable')
    expect(transcribeErrorKey(401, null)).toBe('signIn')
    expect(transcribeErrorKey(429, null)).toBe('busy')
    expect(transcribeErrorKey(502, { success: false })).toBe('failed')
    expect(transcribeErrorKey(200, null)).toBe('failed')
  })
})

describe('/create wires the voice button into the story step', () => {
  const page = readFileSync(resolve(__dirname, '../app/create/page.tsx'), 'utf-8')
  const button = readFileSync(resolve(__dirname, '../hooks/useVoiceToText.ts'), 'utf-8')
  it('adds spoken text to the description within its limit', () => {
    expect(page).toMatch(/<VoiceStoryButton[\s\S]{0,400}appendTranscript\(description, spoken, DESC_MAX\)/)
  })
  it('only records for a signed-in merchant and sends the token', () => {
    expect(page).toMatch(/signedIn=\{!authLoading && !!user\}/)
    expect(button).toMatch(/if \(!signedIn\) \{ fail\('signIn'\); return \}/)
    expect(button).toMatch(/api\/voice\/transcribe`, \{\s*method: 'POST',\s*headers: \{ Authorization: `Bearer \$\{token\}` \}/)
  })
  it('releases the microphone when recording ends', () => {
    expect(button).toMatch(/getTracks\(\)\.forEach\(\(t\) => t\.stop\(\)\)/)
  })
})

describe('voiceEditRoute — what a spoken instruction may do by itself', () => {
  it('applies a small, specific edit straight away', () => {
    expect(voiceEditRoute('Tukar warna butang jadi hijau')).toBe('apply')
    expect(voiceEditRoute('Tambah alamat kedai di bawah')).toBe('apply')
  })
  it('never starts a full regenerate (it spends a credit and replaces the page)', () => {
    expect(voiceEditRoute('Warna terlalu gelap, saya nak nampak lagi modern')).toBe('confirm_regenerate')
    expect(voiceEditRoute('Buat semula laman web ni')).toBe('confirm_regenerate')
    expect(voiceEditRoute('Saya tak berapa suka')).toBe('confirm_regenerate')
    expect(voiceEditRoute('Tukar tajuk. ' + 'Tambah cerita panjang tentang kedai kami. '.repeat(3))).toBe('confirm_regenerate')
  })
  it('never changes the WhatsApp number from a recording alone', () => {
    expect(voiceEditRoute('Tukar nombor WhatsApp jadi 012-3456789')).toBe('confirm_contact')
  })
})

describe('tidySpokenInstruction', () => {
  it('drops the closing full stop and extra spaces', () => {
    expect(tidySpokenInstruction('  Tukar warna  butang\njadi hijau. ')).toBe('Tukar warna butang jadi hijau')
    expect(tidySpokenInstruction('Harga RM7.50')).toBe('Harga RM7.50')
    expect(tidySpokenInstruction(' . ')).toBe('')
  })
})

describe('the editor wires "Cakap untuk ubah" safely', () => {
  const editor = readFileSync(resolve(__dirname, '../app/editor/[id]/page.tsx'), 'utf-8')
  it('runs only the quick edit by itself', () => {
    expect(editor).toMatch(/if \(route === 'apply'\) \{\s*runQuickEdit\(spoken\);\s*return;\s*\}/)
    const handler = editor.slice(editor.indexOf('function handleSpoken'), editor.indexOf('function undoLastEdit'))
    expect(handler).not.toMatch(/runRegenerate|runContactUpdate|setShowRegenerateConfirm/)
  })
  it('shows what was heard and offers an undo for the last edit', () => {
    expect(editor).toMatch(/data-testid="voice-heard"/)
    expect(editor).toMatch(/setLastEdit\(\{ before: html, after: data\.html \}\)/)
    expect(editor).toMatch(/lastEdit && html === lastEdit\.after/)
  })
})
