/**
 * The create page's form, kept in the browser until the site is built.
 *
 * Of 18 people who verified their email in December, one generated a site.
 * Whatever a new merchant typed before signing in, verifying, switching to
 * WhatsApp or having the tab discarded by the phone was gone when they came
 * back (only the menu rows had a draft, see lib/menuRows.ts). The three
 * fields of the first view and the plain settings behind "Tetapan lanjutan"
 * are mirrored here on every change and put back on load.
 *
 * What is kept: text, choices and the addresses of pictures already
 * uploaded. Never a file, never a token. It stays on this device — nothing
 * here is sent anywhere; the form is only sent when Generate is pressed.
 *
 * When it is cleared: when the site is published, when the merchant starts
 * another site, and on sign-out (a shared phone must not show the next
 * person a WhatsApp number). NOT when Generate is pressed: a build that
 * fails minutes later must hand the merchant their form back, not a blank
 * page.
 */

export const CREATE_DRAFT_STORAGE_KEY = 'binaapp:create:draft:v1'
/** Bump when a field changes meaning; an older draft is then dropped, not guessed at. */
export const CREATE_DRAFT_VERSION = 1
/** A draft nobody came back to for this long is thrown away. */
export const CREATE_DRAFT_MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000
/** Typing is saved after this pause, not on every key. */
export const CREATE_DRAFT_DEBOUNCE_MS = 400

const BUSINESS_TYPES = ['auto', 'food', 'clothing', 'salon', 'services', 'bakery', 'general'] as const
const IMAGE_CHOICES = ['none', 'upload', 'ai'] as const
const FREEDOMS = ['designer', 'guided'] as const
const FEATURE_KEYS = ['whatsapp', 'googleMap', 'deliverySystem', 'contactForm', 'socialMedia', 'priceList', 'operatingHours', 'gallery'] as const

export type DraftFeatures = Record<(typeof FEATURE_KEYS)[number], boolean>

export interface CreateDraft {
  businessName: string
  description: string
  whatsappNumber: string
  language: 'ms' | 'en'
  advancedOpen: boolean
  businessType: (typeof BUSINESS_TYPES)[number]
  selectedFeatures: DraftFeatures
  fullAddress: string
  instagram: string
  facebook: string
  tiktok: string
  promoText: string
  testimonials: { text: string; name: string; rating: string }[]
  colorMode: 'light' | 'dark'
  designStyle: string | null
  designBrief: string
  designFreedom: (typeof FREEDOMS)[number]
  imageChoice: (typeof IMAGE_CHOICES)[number]
  multiStyle: boolean
  heroImagePrompt: string
  heroImageUrl: string | null
  logoUrl: string
  paymentMethods: { cod: boolean; qr: boolean }
  /** The merchant switched "cash on delivery" on or off themselves (it is on by default). */
  codTouched: boolean
  fulfillment: { delivery: boolean; deliveryFee: string; minOrder: string; deliveryArea: string; pickup: boolean; pickupAddress: string }
  deliveryArea: string
  deliveryFee: string
  minimumOrder: string
  deliveryHours: string
}

export const EMPTY_CREATE_DRAFT: CreateDraft = {
  businessName: '',
  description: '',
  whatsappNumber: '',
  language: 'ms',
  advancedOpen: false,
  businessType: 'auto',
  selectedFeatures: {
    whatsapp: true, googleMap: false, deliverySystem: false, contactForm: false,
    socialMedia: false, priceList: true, operatingHours: true, gallery: true,
  },
  fullAddress: '',
  instagram: '',
  facebook: '',
  tiktok: '',
  promoText: '',
  testimonials: [],
  colorMode: 'light',
  designStyle: null,
  designBrief: '',
  designFreedom: 'designer',
  imageChoice: 'ai',
  multiStyle: true,
  heroImagePrompt: '',
  heroImageUrl: null,
  logoUrl: '',
  paymentMethods: { cod: true, qr: false },
  codTouched: false,
  fulfillment: { delivery: true, deliveryFee: '5.00', minOrder: '20.00', deliveryArea: '', pickup: false, pickupAddress: '' },
  deliveryArea: '',
  deliveryFee: '',
  minimumOrder: '',
  deliveryHours: '',
}

type StorageLike = { getItem(k: string): string | null; setItem(k: string, v: string): void; removeItem(k: string): void }

function storage(): StorageLike | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null
    return window.localStorage
  } catch {
    return null
  }
}

const str = (v: unknown, max: number, fallback = ''): string =>
  typeof v === 'string' ? v.slice(0, max) : fallback
const bool = (v: unknown, fallback: boolean): boolean => (typeof v === 'boolean' ? v : fallback)
const oneOf = <T extends string>(v: unknown, allowed: readonly T[], fallback: T): T =>
  (typeof v === 'string' && (allowed as readonly string[]).includes(v) ? (v as T) : fallback)
/** Only an address of a picture already uploaded — never a data: blob. */
const httpUrl = (v: unknown): string =>
  (typeof v === 'string' && /^https?:\/\//i.test(v) && v.length <= 2000 ? v : '')

/** Whatever was stored, made safe to put back into the form. Unknown keys
 *  are dropped and wrong types fall back to the form's defaults. */
export function sanitizeCreateDraft(raw: unknown): CreateDraft {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const d = EMPTY_CREATE_DRAFT
  const features = (r.selectedFeatures && typeof r.selectedFeatures === 'object' ? r.selectedFeatures : {}) as Record<string, unknown>
  const pay = (r.paymentMethods && typeof r.paymentMethods === 'object' ? r.paymentMethods : {}) as Record<string, unknown>
  const ful = (r.fulfillment && typeof r.fulfillment === 'object' ? r.fulfillment : {}) as Record<string, unknown>
  const selectedFeatures = { ...d.selectedFeatures }
  for (const key of FEATURE_KEYS) selectedFeatures[key] = bool(features[key], d.selectedFeatures[key])
  return {
    businessName: str(r.businessName, 80),
    description: str(r.description, 5000),
    whatsappNumber: str(r.whatsappNumber, 30),
    language: oneOf(r.language, ['ms', 'en'] as const, d.language),
    advancedOpen: bool(r.advancedOpen, d.advancedOpen),
    businessType: oneOf(r.businessType, BUSINESS_TYPES, d.businessType),
    selectedFeatures,
    fullAddress: str(r.fullAddress, 500),
    instagram: str(r.instagram, 200),
    facebook: str(r.facebook, 200),
    tiktok: str(r.tiktok, 200),
    promoText: str(r.promoText, 200),
    testimonials: (Array.isArray(r.testimonials) ? r.testimonials : [])
      .filter((t): t is Record<string, unknown> => !!t && typeof t === 'object')
      .slice(0, 6)
      .map(t => ({ text: str(t.text, 320), name: str(t.name, 40), rating: /^[1-5]$/.test(String(t.rating ?? '')) ? String(t.rating) : '' })),
    colorMode: oneOf(r.colorMode, ['light', 'dark'] as const, d.colorMode),
    designStyle: typeof r.designStyle === 'string' && r.designStyle ? r.designStyle.slice(0, 60) : null,
    designBrief: str(r.designBrief, 1500),
    designFreedom: oneOf(r.designFreedom, FREEDOMS, d.designFreedom),
    imageChoice: oneOf(r.imageChoice, IMAGE_CHOICES, d.imageChoice),
    multiStyle: bool(r.multiStyle, d.multiStyle),
    heroImagePrompt: str(r.heroImagePrompt, 1000),
    heroImageUrl: httpUrl(r.heroImageUrl) || null,
    logoUrl: httpUrl(r.logoUrl),
    paymentMethods: { cod: bool(pay.cod, d.paymentMethods.cod), qr: bool(pay.qr, d.paymentMethods.qr) },
    codTouched: bool(r.codTouched, d.codTouched),
    fulfillment: {
      delivery: bool(ful.delivery, d.fulfillment.delivery),
      deliveryFee: str(ful.deliveryFee, 12, d.fulfillment.deliveryFee),
      minOrder: str(ful.minOrder, 12, d.fulfillment.minOrder),
      deliveryArea: str(ful.deliveryArea, 300),
      pickup: bool(ful.pickup, d.fulfillment.pickup),
      pickupAddress: str(ful.pickupAddress, 500),
    },
    deliveryArea: str(r.deliveryArea, 300),
    deliveryFee: str(r.deliveryFee, 12),
    minimumOrder: str(r.minimumOrder, 12),
    deliveryHours: str(r.deliveryHours, 120),
  }
}

/** True when the draft holds nothing the merchant typed or chose. */
export function isEmptyCreateDraft(draft: CreateDraft): boolean {
  const { advancedOpen: _a, language: _l, ...rest } = draft
  const { advancedOpen: _b, language: _m, ...empty } = EMPTY_CREATE_DRAFT
  return JSON.stringify(rest) === JSON.stringify(empty)
}

export function saveCreateDraft(
  draft: CreateDraft,
  now: number = Date.now(),
  store: StorageLike | null = storage(),
): void {
  if (!store) return
  try {
    if (isEmptyCreateDraft(draft) && draft.language === EMPTY_CREATE_DRAFT.language) {
      store.removeItem(CREATE_DRAFT_STORAGE_KEY)
      return
    }
    store.setItem(
      CREATE_DRAFT_STORAGE_KEY,
      JSON.stringify({ v: CREATE_DRAFT_VERSION, savedAt: now, draft: sanitizeCreateDraft(draft) }),
    )
  } catch { /* storage full or private mode: the form still works, it just is not remembered */ }
}

/** The remembered form, or null when there is none, it is damaged, it was
 *  written by another version of the form, or it is too old. */
export function loadCreateDraft(
  now: number = Date.now(),
  store: StorageLike | null = storage(),
): CreateDraft | null {
  if (!store) return null
  try {
    const raw = store.getItem(CREATE_DRAFT_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as { v?: unknown; savedAt?: unknown; draft?: unknown } | null
    if (!parsed || typeof parsed !== 'object' || parsed.v !== CREATE_DRAFT_VERSION
      || !parsed.draft || typeof parsed.draft !== 'object') {
      store.removeItem(CREATE_DRAFT_STORAGE_KEY)
      return null
    }
    const savedAt = typeof parsed.savedAt === 'number' ? parsed.savedAt : 0
    if (now - savedAt > CREATE_DRAFT_MAX_AGE_MS) {
      store.removeItem(CREATE_DRAFT_STORAGE_KEY)
      return null
    }
    return sanitizeCreateDraft(parsed.draft)
  } catch {
    try { store.removeItem(CREATE_DRAFT_STORAGE_KEY) } catch { /* ignore */ }
    return null
  }
}

export function clearCreateDraft(store: StorageLike | null = storage()): void {
  if (!store) return
  try { store.removeItem(CREATE_DRAFT_STORAGE_KEY) } catch { /* ignore */ }
}
