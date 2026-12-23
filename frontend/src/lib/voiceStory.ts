// Helpers for the two voice buttons: "Cakap je" on the create page (the
// merchant speaks about the shop and the text lands in the story field)
// and "Cakap untuk ubah" in the editor (the merchant says what to change).

import { detectIntent, detectWhatsappNumberChange } from './aiAssistantIntent'

export const VOICE_MAX_SECONDS = 120
export const VOICE_MIN_MS = 1000

/** First container this browser can record. Chrome and Firefox record
 *  webm/ogg; Safari on iPhone records mp4. '' lets the browser choose. */
export function pickRecorderMime(isSupported: (mime: string) => boolean): string {
  for (const mime of ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus']) {
    try {
      if (isSupported(mime)) return mime
    } catch { /* an old browser throwing on an unknown type */ }
  }
  return ''
}

export function voiceFileName(mime: string): string {
  if (mime.includes('mp4')) return 'cerita.m4a'
  if (mime.includes('ogg')) return 'cerita.ogg'
  return 'cerita.webm'
}

export function formatElapsed(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** The story with the spoken text added after what is already there. */
export function appendTranscript(current: string, spoken: string, max: number): { text: string; truncated: boolean } {
  const add = spoken.replace(/\s+/g, ' ').trim()
  if (!add) return { text: current, truncated: false }
  const base = current.trimEnd()
  const joined = (base ? base + (/[.!?]$/.test(base) ? ' ' : '. ') : '') + add
  return { text: joined.slice(0, max), truncated: joined.length > max }
}

export type VoiceLang = 'ms' | 'en'

const MESSAGES = {
  ms: {
    idle: 'Cakap je',
    hint: 'Malas menaip? Tekan dan ceritakan kedai anda — nama, lokasi, menu, harga. AI tuliskan.',
    stop: 'Berhenti',
    sending: 'Menulis…',
    privacy: 'Rakaman ditukar kepada teks dan tidak disimpan.',
    added: 'Cerita anda dah ditulis — semak ejaan nama dan harga.',
    truncated: 'Cerita dah penuh — sebahagian rakaman tidak dimasukkan.',
    signIn: 'Log masuk dahulu untuk guna suara. Menaip tidak perlukan akaun.',
    unsupported: 'Pelayar ini tidak boleh merakam suara. Sila taip cerita anda.',
    denied: 'Mikrofon disekat. Benarkan mikrofon dalam tetapan pelayar, kemudian cuba lagi.',
    noMic: 'Tiada mikrofon dijumpai pada peranti ini.',
    tooShort: 'Rakaman terlalu pendek. Tekan, cakap, kemudian tekan Berhenti.',
    empty: 'Tak dengar apa-apa. Cuba cakap lebih dekat dengan telefon.',
    busy: 'Terlalu banyak rakaman. Cuba lagi sebentar nanti.',
    unavailable: 'Suara tidak tersedia buat masa ini. Sila taip cerita anda.',
    failed: 'Gagal menukar suara kepada teks. Cuba lagi.',
    editIdle: 'Cakap untuk ubah',
    editHint: 'Tekan dan cakap apa yang anda nak ubah. Cth: "Tukar warna butang jadi hijau".',
    editListening: 'Sedang dengar… tekan Berhenti bila siap.',
    editHeard: 'Saya dengar:',
    editConfirmBig: 'Ini perubahan besar. Semak ayat di bawah, kemudian tekan Laksanakan Perubahan.',
    editConfirmContact: 'Semak nombor WhatsApp di bawah, kemudian tekan Laksanakan Perubahan.',
    editUndo: 'Batal perubahan tadi',
    editUndone: 'Perubahan tadi dibatalkan.',
  },
  en: {
    idle: 'Just talk',
    hint: 'Rather not type? Tap and tell us about your shop — name, location, menu, prices. AI writes it down.',
    stop: 'Stop',
    sending: 'Writing…',
    privacy: 'Your recording is turned into text and not stored.',
    added: 'Your story is written — check the spelling of names and prices.',
    truncated: 'The story is full — part of the recording was left out.',
    signIn: 'Sign in to use voice. Typing needs no account.',
    unsupported: 'This browser cannot record audio. Please type your story.',
    denied: 'The microphone is blocked. Allow it in your browser settings, then try again.',
    noMic: 'No microphone was found on this device.',
    tooShort: 'That recording was too short. Tap, speak, then tap Stop.',
    empty: 'We could not hear anything. Try speaking closer to the phone.',
    busy: 'Too many recordings. Try again in a little while.',
    unavailable: 'Voice is not available right now. Please type your story.',
    failed: 'Could not turn your voice into text. Try again.',
    editIdle: 'Speak to change',
    editHint: 'Tap and say what you want to change. E.g. "Make the button green".',
    editListening: 'Listening… tap Stop when you are done.',
    editHeard: 'I heard:',
    editConfirmBig: 'This is a big change. Check the sentence below, then tap Laksanakan Perubahan.',
    editConfirmContact: 'Check the WhatsApp number below, then tap Laksanakan Perubahan.',
    editUndo: 'Undo that change',
    editUndone: 'That change was undone.',
  },
} as const

export type VoiceMessageKey = keyof typeof MESSAGES['ms']

export function voiceMessage(lang: VoiceLang, key: VoiceMessageKey): string {
  return MESSAGES[lang === 'en' ? 'en' : 'ms'][key]
}

/** Which message a failed getUserMedia() deserves. */
export function micErrorKey(errorName: string | undefined): VoiceMessageKey {
  if (errorName === 'NotAllowedError' || errorName === 'SecurityError') return 'denied'
  if (errorName === 'NotFoundError' || errorName === 'OverconstrainedError') return 'noMic'
  return 'unsupported'
}

/** Which message the transcribe endpoint's answer deserves; null = success. */
export function transcribeErrorKey(status: number, body: { success?: boolean; available?: boolean; text?: string } | null): VoiceMessageKey | null {
  if (status === 401 || status === 403) return 'signIn'
  if (status === 429) return 'busy'
  if (status !== 200 || !body || !body.success) return 'failed'
  if (body.available === false) return 'unavailable'
  if (!body.text || !body.text.trim()) return 'empty'
  return null
}

/** What the editor does with a spoken instruction.
 *
 *  Only a small, specific edit is applied straight away: it changes the
 *  page in the editor and nothing is stored until the merchant saves. A
 *  full regenerate spends a credit and replaces the page, and a WhatsApp
 *  change is written to the live site at once — a misheard word must not
 *  trigger either, so those wait for the merchant to read the sentence
 *  and press the button. */
export type VoiceEditRoute = 'apply' | 'confirm_regenerate' | 'confirm_contact'

export function voiceEditRoute(spoken: string): VoiceEditRoute {
  if (detectWhatsappNumberChange(spoken)) return 'confirm_contact'
  return detectIntent(spoken).intent === 'quick_edit' ? 'apply' : 'confirm_regenerate'
}

/** Speech models end a sentence with a full stop; an instruction reads
 *  better in the prompt box without it. */
export function tidySpokenInstruction(spoken: string): string {
  return spoken.replace(/\s+/g, ' ').trim().replace(/[.。]+$/, '')
}
