/**
 * Create Page - AI Website Generation
 */
'use client'
import { useState, useEffect, useRef } from 'react'
import { localityConflict } from '@/lib/localities'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import { Sparkles, Download, Upload, Eye, Copy, Check, Share2, Layout, FileText, MapPin, Truck, ListChecks, Globe, ChevronDown, X as XIcon } from 'lucide-react'
import VisualImageUpload from './components/VisualImageUpload'
import DevicePreview from './components/DevicePreview'
import MultiDevicePreview from './components/MultiDevicePreview'
import BuildProgress from './components/BuildProgress'
import EarlyPreview from './components/EarlyPreview'
import { imagesLateText, readEarlyPreview, readImagesLate, stillBuildingMessage, watchLateImages, type EarlyPreview as EarlyPreviewData } from '@/lib/earlyPreview'
import VoiceStoryButton from './components/VoiceStoryButton'
import { UpgradeModal } from '@/components/UpgradeModal'
import InstallAppButton from '@/components/pwa/InstallAppButton'
import { AddonPurchaseModal } from '@/components/AddonPurchaseModal'
import { LimitReachedModal } from '@/components/LimitReachedModal'
import { API_BASE_URL, DIRECT_BACKEND_URL } from '@/lib/env'
import { supabase, signOut as customSignOut, getCurrentUser, getStoredToken, getApiAuthToken, ensureValidToken } from '@/lib/supabase'
import { uploadImageFile, UPLOAD_SIGN_IN_MESSAGE } from '@/lib/uploadImage'
import {
  fetchHeroVideoAccess,
  fetchHeroVideoOptions,
  runHeroVideoJob,
  runPreparedHeroVideoJob,
  followPublishedHeroVideoJob,
  heroVideoJobErrorMessage,
  isHeroVideoJobActive,
  type HeroVideoAccess,
  type HeroVideoOptions,
  type HeroVideoJob,
  type PublishHeroVideoOutcome,
} from '@/lib/heroVideo'
import { checkCreateWebsiteAllowed } from '@/lib/quota'
import { GENERATION_POLL_INTERVAL_MS, afterSleep, initialLiveness, observePoll, pollGiveUpMessage, pollVerdict } from '@/lib/generationPoll'
import { normalizePriceInput } from '@/lib/priceInput'
import { appendTranscript } from '@/lib/voiceStory'
import {
  emptyTestimonialRow, promoForRequest, testimonialsForRequest, PROMO_MAX_TEXT, TESTIMONIAL_MAX_NAME,
  TESTIMONIAL_MAX_ROWS, TESTIMONIAL_MAX_TEXT, type TestimonialRow,
} from '@/lib/socialProof'
import { parseMenuPaste, rowsForRequest, categoriesOf, saveMenuRows, loadMenuRows, clearMenuRows, slugMismatchWarning, type MenuRow } from '@/lib/menuRows'
import { looksLikeMenuPaste, firstLineOf, suggestSubdomain, portraitPoster, posterWarning, generateBlockedReason, gatePreviewFromStatus, gatePreviewLine, type GatePreview, type ImageRole } from '@/lib/createGuards'
import {
  BRIEF_EXAMPLES,
  DESIGN_BRIEF_MAX,
  FREEDOM_OPTIONS,
  appendBriefExample,
  buildDesignPayload,
  type DesignFreedom,
} from '@/lib/designBrief'
import { User } from '@supabase/supabase-js'
import { checkImageSafety } from '@/utils/imageModeration'
import toast from 'react-hot-toast'
import { SITE_DOMAINS, DEFAULT_SITE_DOMAIN, HAS_DOMAIN_CHOICE, siteHost, siteUrl, type SiteDomain } from '@/lib/siteDomains'
import { clearPendingGeneration, loadPendingGeneration, savePendingGeneration } from '@/lib/pendingGeneration'
import { CREATE_EXAMPLES, CREATE_TEXT, type CreateExample, type CreateText } from '@/lib/createText'
import {
  CREATE_DRAFT_DEBOUNCE_MS, clearCreateDraft, isEmptyCreateDraft, loadCreateDraft, saveCreateDraft,
} from '@/lib/createDraft'
import { trackFunnel } from '@/lib/funnel'
import { subscriptionGate, websiteLimitGate } from '@/lib/createGate'
import { whatsappProblem } from '@/lib/whatsappNumber'
import type { BuildKind } from '@/lib/buildProgress'
import './create.css'

// The image checks run a vision model, so the backend asks who is calling.
async function jsonHeadersWithAuth(): Promise<Record<string, string>> {
  const token = (await getApiAuthToken()) || getStoredToken()
  return token
    ? { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }
    : { 'Content-Type': 'application/json' }
}

// The optional sections behind "Tetapan lanjutan", in on-screen order.
// (The three things every site needs — name, story, WhatsApp — are the
// first view and are not a step here.)
const CREATE_STEPS = [
  { id: 'jenis', labelKey: 'stepJenis' },
  { id: 'menu', labelKey: 'stepMenu' },
  { id: 'features', labelKey: 'stepFeatures' },
  { id: 'bayaran', labelKey: 'stepBayaran' },
  { id: 'rupa', labelKey: 'stepRupa' },
  { id: 'hero', labelKey: 'stepHero' },
] as const
type CreateStepId = typeof CREATE_STEPS[number]['id']

/** The story box takes what WebsiteGenerationRequest.description takes. */
const DESC_MAX = 5000
/** Shorter than this is not a story the designer can build from. */
const DESC_MIN = 10

// Tap-to-start sentences for the shop story — a blank box is the hardest part.
const STORY_STARTERS = [
  { id: 'lokasi', emoji: '📍', ms: { label: 'Lokasi', text: 'Kedai kami terletak di ' }, en: { label: 'Location', text: 'We are located at ' } },
  { id: 'waktu', emoji: '⏰', ms: { label: 'Waktu buka', text: 'Kami buka setiap hari dari ' }, en: { label: 'Opening hours', text: 'We are open daily from ' } },
  { id: 'laris', emoji: '⭐', ms: { label: 'Paling laris', text: 'Yang paling laris di kedai kami ialah ' }, en: { label: 'Best seller', text: 'Our best seller is ' } },
  { id: 'sejarah', emoji: '📖', ms: { label: 'Sejarah', text: 'Kami mula berniaga sejak ' }, en: { label: 'Our story', text: 'We started in ' } },
  { id: 'pelanggan', emoji: '👥', ms: { label: 'Pelanggan', text: 'Pelanggan kami kebanyakannya ' }, en: { label: 'Customers', text: 'Our customers are mostly ' } },
  { id: 'vibe', emoji: '✨', ms: { label: 'Suasana', text: 'Suasana kedai kami ' }, en: { label: 'Vibe', text: 'The vibe of our shop is ' } },
] as const

interface StyleVariation {
  style: string
  html: string
  preview_image?: string
  thumbnail?: string
  social_preview?: string
  // Multi-style preview (two-pass generation): the direction's name, the
  // designer's reason, and the design plan the pick is refined from.
  name?: string
  description?: string
  plan?: Record<string, unknown>
}

// Blocked subdomain words - must match backend list
const BLOCKED_WORDS = [
  // English offensive
  "fuck", "shit", "ass", "bitch", "dick", "porn", "sex", "xxx",
  "nude", "naked", "kill", "murder", "terrorist", "bomb", "drug",
  "cocaine", "heroin", "weed", "gambling", "casino", "scam", "fraud",

  // Malay offensive
  "babi", "bodoh", "sial", "pukimak", "kimak", "lancau", "pantat",
  "sundal", "jalang", "pelacur", "haram", "celaka", "bangang",
  "bengap", "tolol", "goblok", "anjing", "asu",

  // Religious/Political sensitive (Malaysia)
  "allah", "nabi", "rasul", "agong", "sultan", "kerajaan",

  // Brand/Trademark issues
  "google", "facebook", "instagram", "tiktok", "twitter", "amazon",
  "apple", "microsoft", "netflix", "shopee", "lazada", "grab",

  // Government/Official
  "gov", "government", "polis", "police", "tentera", "army",
  "kementerian", "jabatan", "official", "rasmi",
]

/**
 * Validate subdomain against content policy
 * Returns error message if invalid, null if valid
 */
const validateSubdomain = (subdomain: string, tx: CreateText): string | null => {
  const lower = subdomain.toLowerCase().trim()

  if (lower.length < 3) {
    return tx.subTooShort
  }

  if (lower.length > 30) {
    return tx.subTooLong
  }

  if (!/^[a-z0-9-]+$/.test(lower)) {
    return tx.subBadChars
  }

  if (lower.startsWith('-') || lower.endsWith('-')) {
    return tx.subBadEdge
  }

  for (const word of BLOCKED_WORDS) {
    if (lower.includes(word)) {
      return tx.subReserved
    }
  }

  return null // Valid
}

export default function CreatePage() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const selectedTemplateId = searchParams.get('template') || null
  const [user, setUser] = useState<User | null>(null)
  const [authLoading, setAuthLoading] = useState(true)
  const [description, setDescription] = useState('')
  // The shop's own name. Nothing here used to collect it, so the backend
  // built its AI request from the first word of the description and the
  // model filled the gap with the literal word "Kedai" — in the <h1>, the
  // <title>, og:title, the JSON-LD node and the footer at once. Generation
  // is now blocked without a name, so this field is where it comes from.
  const [businessName, setBusinessName] = useState('')
  const [activeStep, setActiveStep] = useState<CreateStepId>('jenis')
  // The number every WhatsApp CTA points at. Also never collected, which is
  // why generated sites shipped a pulsing green button wired to the
  // pipeline's own example number, +60123456789. No number now means no
  // button at all, so this is the only way to have one.
  const [whatsappNumber, setWhatsappNumber] = useState('')
  const [language, setLanguage] = useState<'ms' | 'en'>('ms')
  // Every word on this page, in the chosen language (lib/createText.ts).
  const tx = CREATE_TEXT[language]
  const deviceLabels = {
    mobile: tx.deviceMobile,
    tablet: tx.deviceTablet,
    desktop: tx.deviceDesktop,
    rotate: tx.deviceRotate,
    frameTitle: tx.deviceFrameTitle,
    viewing: tx.deviceViewing,
    scrollHint: tx.deviceScrollHint,
    allDevices: tx.deviceAll,
  }
  // "Tetapan lanjutan": everything that is not name, story or WhatsApp.
  // Closed by default, and not rendered while closed — Chrome autofills a
  // saved address into fields it finds around a business-name input, seen
  // or not (see the note on the name input).
  const [advancedOpen, setAdvancedOpen] = useState(false)
  // What still stops Generate, shown at the field it is about.
  const [fieldError, setFieldError] = useState<{ field: 'name' | 'story' | 'whatsapp'; message: string } | null>(null)
  const [needAccount, setNeedAccount] = useState(false)
  // A food business with no menu item: the menu box appears in the first
  // view instead of sending the merchant to look for it.
  const [menuNudge, setMenuNudge] = useState(false)
  const generateAfterMenu = useRef(false)
  // The text an example replaced, so one tap brings it back.
  const [exampleUndo, setExampleUndo] = useState<{ name: string; story: string } | null>(null)
  const [draftRestored, setDraftRestored] = useState(false)
  // The build on screen: which steps it has, and when it started.
  const [buildKind, setBuildKind] = useState<BuildKind>('full')
  const [buildStartedAt, setBuildStartedAt] = useState<number | null>(null)
  // The page while its pictures are still being drawn (to look at, not to publish).
  const [earlyPreview, setEarlyPreview] = useState<EarlyPreviewData | null>(null)
  // Stops the watch for pictures that are added after the build finished.
  const stopLateImagesRef = useRef<(() => void) | null>(null)
  useEffect(() => () => { stopLateImagesRef.current?.() }, [])
  const [loading, setLoading] = useState(false)
  const [generatedHtml, setGeneratedHtml] = useState('')
  const [detectedFeatures, setDetectedFeatures] = useState<string[]>([])
  const [templateUsed, setTemplateUsed] = useState('')
  const [error, setError] = useState('')
  const [showPublishModal, setShowPublishModal] = useState(false)
  const [subdomain, setSubdomain] = useState('')
  // One of SITE_DOMAINS — the subdomain is unique across all of them.
  const [siteDomain, setSiteDomain] = useState<SiteDomain>(DEFAULT_SITE_DOMAIN)
  const [subdomainError, setSubdomainError] = useState<string | null>(null)
  const [projectName, setProjectName] = useState('')
  const [publishing, setPublishing] = useState(false)
  const [publishedUrl, setPublishedUrl] = useState('')
  //: Set when /api/publish refuses because a DIFFERENT live site already holds
  //: the requested subdomain. Publishing over it is a merchant's decision, not
  //: a default.
  const [subdomainConflict, setSubdomainConflict] = useState<
    { subdomain: string; existingName: string } | null
  >(null)
  // The row the publish created. Export and copy read the LIVE page from it
  // once published: generatedHtml is the generation-time copy and never
  // learns about a hero video that lands after publish (maka: exported
  // 7½ minutes after the clip existed, no <video> in the file).
  const publishedWebsiteIdRef = useRef<string>('')
  const [copied, setCopied] = useState(false)
  const [shareMenuOpen, setShareMenuOpen] = useState(false)
  const shareMenuRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!shareMenuOpen) return
    const onDown = (e: MouseEvent | TouchEvent) => {
      if (shareMenuRef.current && !shareMenuRef.current.contains(e.target as Node)) {
        setShareMenuOpen(false)
      }
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setShareMenuOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('touchstart', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('touchstart', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [shareMenuOpen])
  const [uploadedImages, setUploadedImages] = useState<{
    hero: string | null
    gallery: MenuRow[]
  }>({ hero: null, gallery: [] })
  // The menu rows are the one input with no other draft: a reload, a tab
  // the phone discarded, or an auth bounce used to take all of them with
  // it (32 items typed, `menu_items: []` sent). They are mirrored to
  // localStorage on every change and restored on mount; cleared when the
  // site is published or the form is reset for a new site.
  const menuRowsRestored = useRef(false)
  useEffect(() => {
    if (menuRowsRestored.current) return
    menuRowsRestored.current = true
    const saved = loadMenuRows()
    if (saved.length > 0) {
      setUploadedImages(prev => (prev.gallery.length === 0 ? { ...prev, gallery: saved } : prev))
    }
  }, [])
  useEffect(() => {
    if (!menuRowsRestored.current) return
    saveMenuRows(uploadedImages.gallery)
  }, [uploadedImages.gallery])
  const [menuPasteOpen, setMenuPasteOpen] = useState(false)
  const [menuPasteText, setMenuPasteText] = useState('')

  // V3 inline upload UI state (replaces VisualImageUpload sub-component).
  // These are ephemeral UX-only refs — uploadedImages above remains the
  // source of truth that flows to the backend.
  const [heroPreview, setHeroPreview] = useState<string>('')
  // The merchant's logo: header, footer and favicon are built from it on
  // the backend. Without it the page shows a letter badge.
  const [logoUrl, setLogoUrl] = useState<string>('')
  const [uploadingLogo, setUploadingLogo] = useState(false)
  const [uploadingHero, setUploadingHero] = useState(false)
  const [menuPreviews, setMenuPreviews] = useState<Record<number, string>>({})
  const [uploadingMenuIdx, setUploadingMenuIdx] = useState<number | null>(null)
  // V3 publish modal: tracks whether user clicked "Check availability" so we
  // can display the 5-state machine (edit/available/taken/publishing/success)
  // derived from existing subdomain/subdomainError/publishing/publishedUrl.
  const [pubChecked, setPubChecked] = useState(false)
  // Create-page guards (quality system, stage 4). The subdomain follows the
  // business name until the merchant edits it; a hero upload that looks
  // like a poster gets a warning; the job's visual-gate screenshot is the
  // preview the merchant checks before publishing.
  const [subdomainTouched, setSubdomainTouched] = useState(false)
  const [checkingSubdomain, setCheckingSubdomain] = useState(false)
  const [heroPosterWarning, setHeroPosterWarning] = useState<'text' | 'portrait' | null>(null)
  const [gatePreview, setGatePreview] = useState<GatePreview | null>(null)
  const [previewSeen, setPreviewSeen] = useState(false)

  // AI listening: when the brief is too thin to plan from, the designer
  // asks these before generating instead of inventing.
  const [listenQuestions, setListenQuestions] = useState<string[]>([])
  const [listenAnswers, setListenAnswers] = useState<string[]>([])
  const [showListening, setShowListening] = useState(false)
  // Location mismatch (Round 2): the story names one place and the address
  // another. Generation is blocked until the merchant says which is right.
  type LocationConflict = { kind: string; story: string; address: string; question: string; question_en: string }
  const [locationConflicts, setLocationConflicts] = useState<LocationConflict[]>([])
  const [locationResolution, setLocationResolution] = useState<Record<string, 'story' | 'address'>>({})
  const [showLocationModal, setShowLocationModal] = useState(false)
  // A multi-style pick being refined into the full page: when its job
  // completes, open the design instead of showing a one-card gallery.
  const refiningRef = useRef(false)

  const [multiStyle, setMultiStyle] = useState(true)
  const [styleVariations, setStyleVariations] = useState<StyleVariation[]>([])
  const [selectedStyle, setSelectedStyle] = useState<string | null>(null)
  const [generatePreviews, setGeneratePreviews] = useState(false)

  const [previewMode, setPreviewMode] = useState<'single' | 'multi'>('single')
  const [progress, setProgress] = useState(0)

  // CRITICAL: Track current job ID and polling interval to prevent stale polling
  const [currentJobId, setCurrentJobId] = useState<string | null>(null)
  const pollIntervalRef = useRef<NodeJS.Timeout | null>(null)

  // Track progress updates for stale detection
  const [lastProgressUpdate, setLastProgressUpdate] = useState<Date | null>(null)
  const [lastProgress, setLastProgress] = useState<number>(0)
  const [staleWarning, setStaleWarning] = useState<boolean>(false)
  const staleCheckRef = useRef<number>(0) // Count of polls with same progress

  // Upgrade/Addon modal states
  const [showUpgradeModal, setShowUpgradeModal] = useState(false)
  const [showAddonModal, setShowAddonModal] = useState(false)
  const [showLimitModal, setShowLimitModal] = useState(false)
  const [limitModalData, setLimitModalData] = useState<{
    resourceType: 'website' | 'menu_item' | 'ai_hero' | 'ai_image' | 'zone' | 'rider';
    currentUsage: number;
    limit: number | null;
    canBuyAddon: boolean;
    addonPrice?: number;
  } | null>(null)
  const [selectedAddon, setSelectedAddon] = useState<{
    type: string;
    label: string;
    price: number;
    quantity?: number;
    is_recurring?: boolean;
  } | null>(null)
  const [targetTier, setTargetTier] = useState<string>('starter')
  const [currentTier, setCurrentTier] = useState<string>('free')
  // Free plan with an admin-granted 7-day publish trial may publish.
  const [hasPublishTrial, setHasPublishTrial] = useState(false)
  const [limitWarning, setLimitWarning] = useState<string | null>(null)
  const [hasActiveSubscription, setHasActiveSubscription] = useState<boolean | null>(null)
  const [subscriptionLoading, setSubscriptionLoading] = useState(true)
  const [isAtLimit, setIsAtLimit] = useState(false)

  // Feature selector states
  const [selectedFeatures, setSelectedFeatures] = useState({
    whatsapp: true,          // WhatsApp button
    googleMap: false,        // Google Map embed
    deliverySystem: false,   // Delivery ordering
    contactForm: false,      // Contact form
    socialMedia: false,      // Social media links
    priceList: true,         // Show prices on menu
    operatingHours: true,    // Show operating hours
    gallery: true,           // Photo gallery section
  })

  // Business type state - for dynamic categories and labels
  const [businessType, setBusinessType] = useState<'auto' | 'food' | 'clothing' | 'salon' | 'services' | 'bakery' | 'general'>('auto')
  const [colorMode, setColorMode] = useState<'light' | 'dark'>('light')
  // Explicit design-style pick; null = "Auto" (the design system decides).
  const [designStyle, setDesignStyle] = useState<string | null>(null)
  // Senior Designer mode: the merchant's free-text design direction (the
  // highest-priority design input for the AI designer) and how much
  // freedom the AI gets. 'designer' = AI writes its own concept (default).
  const [designBrief, setDesignBrief] = useState('')
  const [designFreedom, setDesignFreedom] = useState<DesignFreedom>('designer')

  // STRICT IMAGE CONTROL - Explicit user choice for images
  // 'none' = No images (text-only website)
  // 'upload' = Use only user-uploaded images
  // 'ai' = AI-generated images
  // AI images are free (glm-image, free-by-default budget) — default to
  // 'ai' so every new site ships with pictures unless the user opts out.
  const [imageChoice, setImageChoice] = useState<'none' | 'upload' | 'ai'>('ai')

  // Hero VIDEO background (GLM CogVideoX, see lib/heroVideo.ts). The clip is
  // generated against the stored site, so it can only start once Publish has
  // created the website row — the card here records the wish, handlePublish
  // launches the job, and the "Website Published!" bar shows its progress.
  // options: undefined = loading, null = feature switched off server-side
  // (the card hides itself), object = the style presets.
  const [heroVideoOptions, setHeroVideoOptions] = useState<HeroVideoOptions | null | undefined>(undefined)
  const [heroVideoWanted, setHeroVideoWanted] = useState(false)
  const HERO_VIDEO_WANTED_KEY = 'binaapp:hero-video:wanted'
  const HERO_VIDEO_STYLE_KEY = 'binaapp:hero-video:style'
  const setHeroVideoWantedRemembered = (next: boolean) => {
    setHeroVideoWanted(next)
    try { window.localStorage.setItem(HERO_VIDEO_WANTED_KEY, next ? '1' : '0') } catch { /* ignore */ }
  }
  const setHeroVideoStyleRemembered = (next: string) => {
    setHeroVideoStyle(next)
    try { window.localStorage.setItem(HERO_VIDEO_STYLE_KEY, next) } catch { /* ignore */ }
  }
  const [heroVideoStyle, setHeroVideoStyle] = useState('cinematic')
  const [heroVideoPrompt, setHeroVideoPrompt] = useState('')
  // The hero VISUAL the merchant wants. Distinct from heroVideoPrompt,
  // which describes MOTION applied to that visual after publish.
  const [heroImagePrompt, setHeroImagePrompt] = useState('')
  const [heroVideoJob, setHeroVideoJob] = useState<HeroVideoJob | null>(null)
  // Free access (admin / plan) or prepaid RM5 credits. null = not loaded.
  const [heroVideoAccess, setHeroVideoAccess] = useState<HeroVideoAccess | null>(null)
  const [heroVideoError, setHeroVideoError] = useState<string | null>(null)
  const heroVideoWebsiteId = useRef<string | null>(null)
  // The clip prepared the moment generation started (no site yet). Sent
  // with /api/publish as hero_video_job_id so the page goes live WITH it.
  //
  // MIRRORED IN localStorage. A ref does not survive what merchants
  // actually do between preparing a clip and publishing: mimk prepared one
  // at 05:06, went through the Starter payment redirect, came back and
  // published at 05:47 with an empty ref. The publish carried no id, the
  // site went live static, and a second clip was generated against it while
  // the first sat finished and unclaimed. (The server can now also find an
  // unclaimed clip by owner — see resolve_prepared_hero_video — but an
  // exact id is better than a good guess.)
  const preparedHeroVideoJobId = useRef<string | null>(null)
  // The same id, read back from a PREVIOUS page load. Kept apart from the
  // ref above on purpose: it is offered to the publish, and never allowed
  // to stand in for a clip this session prepared — a stale id must not stop
  // a new generation from starting its own.
  const restoredHeroVideoJobId = useRef<string | null>(null)
  const HERO_VIDEO_PREPARED_KEY = 'binaapp:hero-video:prepared-job'
  //: Older than this and the clip is either applied, refunded, or for a
  //: project the merchant has moved on from. Matches the server's own
  //: adoption window (HERO_VIDEO_ADOPT_WINDOW_SECONDS).
  const HERO_VIDEO_PREPARED_TTL_MS = 3 * 60 * 60 * 1000
  const rememberPreparedHeroVideoJob = (jobId: string | null) => {
    preparedHeroVideoJobId.current = jobId
    if (jobId) restoredHeroVideoJobId.current = null
    try {
      if (jobId) {
        window.localStorage.setItem(
          HERO_VIDEO_PREPARED_KEY, JSON.stringify({ id: jobId, at: Date.now() })
        )
      } else {
        restoredHeroVideoJobId.current = null
        window.localStorage.removeItem(HERO_VIDEO_PREPARED_KEY)
      }
    } catch { /* storage unavailable — the ref alone still works in-session */ }
  }
  const heroVideoStopped = useRef(false)

  useEffect(() => {
    heroVideoStopped.current = false
    let cancelled = false
    // Remember the merchant's last choice across sites: a founder building
    // several sites in a row should not have to re-arm the toggle each time.
    try {
      if (window.localStorage.getItem(HERO_VIDEO_WANTED_KEY) === '1') setHeroVideoWanted(true)
      const savedStyle = window.localStorage.getItem(HERO_VIDEO_STYLE_KEY)
      if (savedStyle) setHeroVideoStyle(savedStyle)
      // A clip prepared before this page reloaded (or before the payment
      // redirect) is still waiting on the server. Pick the id back up so the
      // publish can claim it BY NAME rather than leaving the server to find
      // it by owner — or the merchant to pay for a second one.
      const savedJob = window.localStorage.getItem(HERO_VIDEO_PREPARED_KEY)
      if (savedJob) {
        const parsed = JSON.parse(savedJob)
        if (parsed?.id && Date.now() - (parsed.at || 0) < HERO_VIDEO_PREPARED_TTL_MS) {
          restoredHeroVideoJobId.current = String(parsed.id)
        } else {
          window.localStorage.removeItem(HERO_VIDEO_PREPARED_KEY)
        }
      }
    } catch { /* storage unavailable — defaults stand */ }
    fetchHeroVideoOptions()
      .then(async (opts) => {
        if (cancelled) return
        setHeroVideoOptions(opts)
        if (!opts) return
        try {
          const access = await fetchHeroVideoAccess(await getApiAuthToken())
          if (!cancelled) setHeroVideoAccess(access)
        } catch {
          if (!cancelled) setHeroVideoAccess(null)
        }
      })
      .catch(() => { if (!cancelled) setHeroVideoOptions(null) })
    return () => {
      cancelled = true
      heroVideoStopped.current = true
    }
  }, [])

  // Delivery system states
  const [deliveryArea, setDeliveryArea] = useState('')
  const [deliveryFee, setDeliveryFee] = useState('')
  const [minimumOrder, setMinimumOrder] = useState('')
  const [deliveryHours, setDeliveryHours] = useState('')

  // Payment methods state (QR + COD only)
  const [paymentMethods, setPaymentMethods] = useState({
    cod: true,  // Cash on Delivery
    qr: false   // QR Payment (DuitNow/TNG/Bank)
  })
  // Cash on delivery is ON by default, so "on" alone does not mean the
  // merchant offers it. The backend hides it for service businesses unless
  // the merchant switched it themselves (payment.cod_explicit).
  const [codTouched, setCodTouched] = useState(false)
  const [paymentQR, setPaymentQR] = useState<File | null>(null)
  const [paymentQRPreview, setPaymentQRPreview] = useState<string>('')

  // Fulfillment options state
  const [fulfillment, setFulfillment] = useState({
    delivery: true,
    deliveryFee: '5.00',
    minOrder: '20.00',
    deliveryArea: '',
    pickup: false,
    pickupAddress: ''
  })

  // Google Map state
  const [fullAddress, setFullAddress] = useState('')
  // Same comparison the backend validator makes (business_identity.localities_in),
  // shown before Generate: a story set in Shah Alam and an address in Kota
  // Damansara went out on one page (bji). Null when either side names nothing.
  const addressLocalityConflict = localityConflict(description, fullAddress)

  // "Create Another" used to reset only the OUTPUT (generated HTML, style
  // variations, publish state). Every merchant input survived into the next
  // site built in the same session: the address, the WhatsApp number, the
  // socials, the delivery settings, the ticked features. That is how a site
  // whose address field was never touched published the PREVIOUS site's
  // address (bji: Kota Damansara on a Shah Alam shop — it was in the
  // generation payload because the form sent it). A new site starts from a
  // blank form.
  // The subdomain is suggested from the business name (kedai-mak-teh) until
  // the merchant types their own — a slug one letter off the name went live
  // and stayed wrong (ayamgepukpaglima).
  useEffect(() => {
    if (subdomainTouched) return
    const suggested = suggestSubdomain(businessName)
    setSubdomain(suggested)
    setSubdomainError(suggested ? validateSubdomain(suggested, tx) : null)
    setPubChecked(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the wording follows the language; only the name drives the suggestion
  }, [businessName, subdomainTouched])

  const resetMerchantInputs = () => {
    setDescription('')
    setBusinessName('')
    setWhatsappNumber('')
    setFullAddress('')
    setInstagram('')
    setFacebook('')
    setTiktok('')
    setPromoText('')
    setTestimonialRows([])
    setDeliveryArea('')
    setDeliveryFee('')
    setMinimumOrder('')
    setDeliveryHours('')
    setFulfillment({ delivery: true, deliveryFee: '5.00', minOrder: '20.00', deliveryArea: '', pickup: false, pickupAddress: '' })
    setPaymentMethods({ cod: true, qr: false })
    setCodTouched(false)
    setPaymentQR(null)
    setPaymentQRPreview('')
    setUploadedImages({ hero: null, gallery: [] })
    clearMenuRows()
    clearCreateDraft()
    setDraftRestored(false)
    setExampleUndo(null)
    setFieldError(null)
    setMenuNudge(false)
    setNeedAccount(false)
    setLogoUrl('')
    setHeroPreview('')
    setMenuPreviews({})
    setSelectedFeatures({
      whatsapp: true, googleMap: false, deliverySystem: false, contactForm: false,
      socialMedia: false, priceList: true, operatingHours: true, gallery: true,
    })
    setBusinessType('auto')
    setDesignBrief('')
    setHeroImagePrompt('')
    setSubdomain('')
    setProjectName('')
    setSubdomainTouched(false)
    setHeroPosterWarning(null)
    setGatePreview(null)
    setPreviewSeen(false)
    publishedWebsiteIdRef.current = ''
  }

  // Social media states
  const [instagram, setInstagram] = useState('')
  const [facebook, setFacebook] = useState('')
  const [tiktok, setTiktok] = useState('')

  // Optional sections of the generated site: the merchant's own promotion
  // line and their customers' words. Sent verbatim; never written for them.
  const [promoText, setPromoText] = useState('')
  const [testimonialRows, setTestimonialRows] = useState<TestimonialRow[]>([])
  const updateTestimonialRow = (index: number, patch: Partial<TestimonialRow>) =>
    setTestimonialRows(rows => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)))

  // ── The form survives a refresh, a sign-in and an email verification ──
  // Restored once on load; saved a moment after every change. Kept until
  // the site is published or the merchant starts another one — not
  // cleared when Generate is pressed, because a build that fails minutes
  // later must give the form back. See lib/createDraft.ts.
  const draftLoaded = useRef(false)
  useEffect(() => {
    if (draftLoaded.current) return
    draftLoaded.current = true
    const d = loadCreateDraft()
    if (!d) return
    setLanguage(d.language)
    setBusinessName(prev => prev || d.businessName)
    setDescription(prev => prev || d.description)
    setWhatsappNumber(prev => prev || d.whatsappNumber)
    setAdvancedOpen(d.advancedOpen)
    setBusinessType(d.businessType)
    setSelectedFeatures(d.selectedFeatures)
    setFullAddress(d.fullAddress)
    setInstagram(d.instagram)
    setFacebook(d.facebook)
    setTiktok(d.tiktok)
    setPromoText(d.promoText)
    setTestimonialRows(d.testimonials)
    setColorMode(d.colorMode)
    setDesignStyle(d.designStyle)
    setDesignBrief(d.designBrief)
    setDesignFreedom(d.designFreedom)
    setImageChoice(d.imageChoice)
    setMultiStyle(d.multiStyle)
    setHeroImagePrompt(d.heroImagePrompt)
    if (d.heroImageUrl) setUploadedImages(prev => (prev.hero ? prev : { ...prev, hero: d.heroImageUrl }))
    setLogoUrl(d.logoUrl)
    setPaymentMethods(d.paymentMethods)
    setCodTouched(d.codTouched)
    setFulfillment(d.fulfillment)
    setDeliveryArea(d.deliveryArea)
    setDeliveryFee(d.deliveryFee)
    setMinimumOrder(d.minimumOrder)
    setDeliveryHours(d.deliveryHours)
    if (!isEmptyCreateDraft(d)) setDraftRestored(true)
  }, [])
  useEffect(() => {
    if (!draftLoaded.current) return
    const timer = setTimeout(() => {
      saveCreateDraft({
        businessName, description, whatsappNumber, language, advancedOpen, businessType, selectedFeatures,
        fullAddress, instagram, facebook, tiktok, promoText, testimonials: testimonialRows, colorMode,
        designStyle, designBrief, designFreedom, imageChoice, multiStyle, heroImagePrompt,
        heroImageUrl: uploadedImages.hero, logoUrl, paymentMethods, codTouched, fulfillment,
        deliveryArea, deliveryFee, minimumOrder, deliveryHours,
      })
    }, CREATE_DRAFT_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [
    businessName, description, whatsappNumber, language, advancedOpen, businessType, selectedFeatures,
    fullAddress, instagram, facebook, tiktok, promoText, testimonialRows, colorMode, designStyle,
    designBrief, designFreedom, imageChoice, multiStyle, heroImagePrompt, uploadedImages.hero, logoUrl,
    paymentMethods, codTouched, fulfillment, deliveryArea, deliveryFee, minimumOrder, deliveryHours,
  ])

  // Funnel counts (lib/funnel.ts): the step's name only, once per tab
  // session — never what was typed.
  useEffect(() => { trackFunnel('create_viewed') }, [])
  const hasName = businessName.trim().length > 0
  const hasStory = description.trim().length > 0
  useEffect(() => { if (hasName) trackFunnel('name_filled') }, [hasName])
  useEffect(() => { if (hasStory) trackFunnel('story_filled') }, [hasStory])

  // Handle QR image upload
  const handleQRUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) {
      setPaymentQR(file)
      const reader = new FileReader()
      reader.onloadend = () => {
        setPaymentQRPreview(reader.result as string)
      }
      reader.readAsDataURL(file)
    }
  }

  // ─────────────────────────────────────────────
  // Inline hero/menu image upload (V3, Path 2)
  // Mirrors VisualImageUpload's contract:
  //   - POST ${API_BASE_URL}/api/upload-image multipart
  //   - checkImageSafety() before upload, fail-open on errors
  //   - Stores final url in uploadedImages.{hero|gallery[].url}
  // ─────────────────────────────────────────────
  const validateImageFile = (file: File): string | null => {
    if (file.size > 8 * 1024 * 1024) return tx.fileTooBig
    if (!/^image\/(png|jpeg|jpg|webp)$/.test(file.type)) return tx.fileBadFormat
    return null
  }

  // Photos are stored under the merchant's account, so a visitor who has
  // not signed in is told so before the file picker opens (and before a
  // dropped or pasted file is read). Typing the shop's details needs no
  // account.
  const guestBlockedFromUpload = (): boolean => {
    if (authLoading || user) return false
    toast.error(UPLOAD_SIGN_IN_MESSAGE, { id: 'upload-sign-in' })
    return true
  }
  const guardUploadClick = (e: React.MouseEvent<HTMLInputElement>) => {
    if (guestBlockedFromUpload()) e.preventDefault()
  }

  const uploadImageToBackend = (file: File): Promise<string> =>
    uploadImageFile(file, async () => (await getApiAuthToken()) || getStoredToken())

  const handleHeroFile = async (file: File) => {
    if (guestBlockedFromUpload()) return
    const v = validateImageFile(file)
    if (v) { toast.error(v); return }
    const moderation = await checkImageSafety(file)
    if (!moderation.allowed) { toast.error(moderation.message); return }
    const preview = URL.createObjectURL(file)
    if (heroPreview) URL.revokeObjectURL(heroPreview)
    setHeroPreview(preview)
    setUploadingHero(true)
    try {
      const url = await uploadImageToBackend(file)
      setUploadedImages(prev => ({ ...prev, hero: url }))
      void checkHeroRole(file, url)
    } catch (err: any) {
      toast.error(err.message || tx.uploadFailed)
      URL.revokeObjectURL(preview)
      setHeroPreview('')
    } finally {
      setUploadingHero(false)
    }
  }

  // A menu board or a promo poster makes a bad hero: it is cropped top and
  // bottom and its text cannot be read. The pixels say "portrait" at once;
  // the backend's vision check says "text-heavy" for a landscape board.
  const checkHeroRole = async (file: File, url: string) => {
    setHeroPosterWarning(null)
    let role: ImageRole | null = null
    try {
      const bmp = await createImageBitmap(file)
      if (portraitPoster(bmp.width, bmp.height)) role = { poster: true, portrait: true, text_heavy: false, width: bmp.width, height: bmp.height }
      bmp.close()
    } catch { /* no local dimensions; the backend probe still runs */ }
    if (!role) {
      try {
        const res = await fetch(`${DIRECT_BACKEND_URL}/api/image/role`, {
          method: 'POST',
          headers: await jsonHeadersWithAuth(),
          body: JSON.stringify({ image_url: url }),
        })
        const data = await res.json()
        if (res.ok && data.success && data.poster) role = data as ImageRole
      } catch { /* best effort */ }
    }
    setHeroPosterWarning(role && posterWarning(role) ? (role.text_heavy ? 'text' : 'portrait') : null)
  }

  // "Guna sebagai papan menu": the poster leaves the hero slot, becomes a
  // menu row, and the vision model reads its items.
  const moveHeroToMenuBoard = () => {
    const url = uploadedImages.hero
    if (!url) return
    const idx = uploadedImages.gallery.length
    setUploadedImages(prev => ({ hero: null, gallery: [...prev.gallery, { url, name: '', price: '' }] }))
    if (heroPreview) URL.revokeObjectURL(heroPreview)
    setHeroPreview('')
    setHeroPosterWarning(null)
    toast.success(tx.heroMovedToMenu)
    void readMenuFromImage(idx, url)
  }

  const handleLogoFile = async (file: File) => {
    if (guestBlockedFromUpload()) return
    const v = validateImageFile(file)
    if (v) { toast.error(v); return }
    setUploadingLogo(true)
    try {
      const url = await uploadImageToBackend(file)
      setLogoUrl(url)
    } catch (err: any) {
      toast.error(err.message || tx.logoUploadFailed)
    } finally {
      setUploadingLogo(false)
    }
  }

  const removeHero = () => {
    if (heroPreview) URL.revokeObjectURL(heroPreview)
    setHeroPreview('')
    setUploadedImages(prev => ({ ...prev, hero: null }))
  }

  const handleHeroInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) handleHeroFile(file)
    e.target.value = ''
  }

  const handleHeroDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    const file = e.dataTransfer.files?.[0]
    if (file) handleHeroFile(file)
  }

  // Menu items (uploadedImages.gallery is source of truth)
  const ensureGalleryRow = (idx: number): MenuRow[] => {
    const cur = uploadedImages.gallery
    if (idx < cur.length) return cur
    const next = [...cur]
    while (next.length <= idx) next.push({ url: '', name: '', price: '' })
    return next
  }

  const updateMenuField = (idx: number, patch: Partial<MenuRow>) => {
    setUploadedImages(prev => {
      const arr = [...prev.gallery]
      while (arr.length <= idx) arr.push({ url: '', name: '', price: '' })
      arr[idx] = { ...arr[idx], ...patch }
      return { ...prev, gallery: arr }
    })
  }

  const addMenuItemRow = () => {
    setUploadedImages(prev => ({ ...prev, gallery: [...prev.gallery, { url: '', name: '', price: '' }] }))
  }

  // A photographed menu board IS the menu. Two test merchants uploaded one
  // into a row and typed nothing, and both sites were built with no items.
  // The vision model reads the board into rows the merchant reviews here.
  const [readingMenuIdx, setReadingMenuIdx] = useState<number | null>(null)
  const readMenuFromImage = async (idx: number, imageUrl?: string) => {
    const url = imageUrl || uploadedImages.gallery[idx]?.url
    if (!url) { toast.error(tx.menuBoardFirst); return }
    setReadingMenuIdx(idx)
    try {
      const res = await fetch(`${DIRECT_BACKEND_URL}/api/menu/read-image`, {
        method: 'POST',
        headers: await jsonHeadersWithAuth(),
        body: JSON.stringify({ image_url: url }),
      })
      const data = await res.json()
      if (!res.ok || !data.success) throw new Error(data.error || tx.menuReadFailed)
      if (data.available === false) { toast.error(tx.menuReadUnavailable); return }
      const items = (Array.isArray(data.items) ? data.items : []) as { name: string; price?: string; category?: string }[]
      if (!data.is_menu || items.length === 0) { toast.error(tx.menuReadNone); return }
      setUploadedImages(prev => {
        const kept = prev.gallery.filter((g, i) => i === idx || g.name || g.price || (g.url && i !== idx))
        const existing = new Set(kept.map(g => (g.name || '').trim().toLowerCase()).filter(Boolean))
        const fresh = items
          .filter(it => it.name && !existing.has(it.name.trim().toLowerCase()))
          .map(it => ({ url: '', name: it.name.trim(), price: normalizePriceInput(it.price || ''), category: (it.category || '').trim() }))
        return { ...prev, gallery: [...kept, ...fresh] }
      })
      toast.success(tx.menuBoardRead(items.length))
    } catch (err: any) {
      toast.error(err.message || tx.menuReadImageFailed)
    } finally {
      setReadingMenuIdx(null)
    }
  }

  // A whole menu pasted at once ("Set Ayam: Set A – Ayam Gepuk 12.50 | ...")
  // becomes rows with their section labels. Appended after the rows that
  // already exist; blank rows are dropped so the list stays tidy.
  const importMenuPasteText = (text: string): MenuRow[] => {
    const parsed = parseMenuPaste(text)
    if (parsed.length === 0) return []
    setUploadedImages(prev => ({
      ...prev,
      gallery: [...prev.gallery.filter(g => g.name || g.price || g.url), ...parsed],
    }))
    return parsed
  }

  const importMenuPaste = () => {
    const parsed = importMenuPasteText(menuPasteText)
    if (parsed.length === 0) { toast.error(tx.needMenuNone); return }
    setMenuPasteText('')
    setMenuPasteOpen(false)
    toast.success(tx.menuItemsImported(parsed.length, categoriesOf(parsed).length))
  }

  // A whole menu pasted into the NAME box (it happens: the merchant copies
  // their menu and lands in the first field) goes to the bulk parser, not
  // into the business name.
  const handleBusinessNamePaste = (e: React.ClipboardEvent<HTMLInputElement>) => {
    const text = e.clipboardData?.getData('text') ?? ''
    if (!looksLikeMenuPaste(text)) return
    e.preventDefault()
    const parsed = importMenuPasteText(text)
    if (!businessName.trim()) {
      const first = firstLineOf(text)
      if (first && !/\d/.test(first) && !first.includes('|')) setBusinessName(first.replace(/:$/, '').slice(0, 80))
    }
    if (parsed.length > 0) {
      toast.success(tx.menuListDetected(parsed.length))
      document.getElementById('v3-menu-upload-0')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    } else {
      toast.error(tx.menuListUnreadable)
    }
  }

  const removeMenuItemRow = (idx: number) => {
    setMenuPreviews(prev => {
      const next = { ...prev }
      if (next[idx]) URL.revokeObjectURL(next[idx])
      delete next[idx]
      const shifted: Record<number, string> = {}
      Object.entries(next).forEach(([k, v]) => {
        const n = Number(k)
        shifted[n > idx ? n - 1 : n] = v
      })
      return shifted
    })
    setUploadedImages(prev => ({ ...prev, gallery: prev.gallery.filter((_, i) => i !== idx) }))
  }

  const handleMenuFile = async (idx: number, file: File) => {
    if (guestBlockedFromUpload()) return
    const v = validateImageFile(file)
    if (v) { toast.error(v); return }
    const moderation = await checkImageSafety(file)
    if (!moderation.allowed) { toast.error(moderation.message); return }
    const preview = URL.createObjectURL(file)
    setMenuPreviews(prev => {
      const next = { ...prev }
      if (next[idx]) URL.revokeObjectURL(next[idx])
      next[idx] = preview
      return next
    })
    // Make sure a row exists at this index
    const baseline = ensureGalleryRow(idx)
    if (baseline !== uploadedImages.gallery) {
      setUploadedImages(prev => ({ ...prev, gallery: baseline }))
    }
    setUploadingMenuIdx(idx)
    try {
      const url = await uploadImageToBackend(file)
      updateMenuField(idx, { url })
    } catch (err: any) {
      toast.error(err.message || tx.uploadFailed)
      URL.revokeObjectURL(preview)
      setMenuPreviews(prev => { const n = { ...prev }; delete n[idx]; return n })
    } finally {
      setUploadingMenuIdx(null)
    }
  }

  const handleMenuInputChange = (idx: number) => (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) handleMenuFile(idx, file)
    e.target.value = ''
  }

  const clearMenuImage = (idx: number) => {
    setMenuPreviews(prev => {
      const n = { ...prev }
      if (n[idx]) URL.revokeObjectURL(n[idx])
      delete n[idx]
      return n
    })
    updateMenuField(idx, { url: '' })
  }

  // Cleanup blob preview URLs on unmount to prevent memory leaks
  useEffect(() => {
    return () => {
      if (heroPreview) URL.revokeObjectURL(heroPreview)
      Object.values(menuPreviews).forEach(u => { if (u) URL.revokeObjectURL(u) })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    checkUser()
  }, [])

  // Check website limit on page load via the backend (service role; sees
  // RLS-hidden rows). The frontend supabase anon client can't be trusted
  // for this — see lib/supabase.ts signIn() note.
  useEffect(() => {
    const checkLimit = async () => {
      try {
        const quota = await checkCreateWebsiteAllowed()
        if (quota.allowed || quota.unlimited || quota.limit === null) return
        // requiresRenewal handled elsewhere by SubscriptionExpiredBanner;
        // don't show the "X/0" limit modal for it.
        if (quota.requiresRenewal) return

        setIsAtLimit(true)
        setLimitModalData({
          resourceType: 'website',
          currentUsage: quota.currentUsage,
          limit: quota.totalAllowed ?? quota.limit,
          canBuyAddon: quota.canBuyAddon,
          addonPrice: quota.addonPrice ?? 5,
        })
        setShowLimitModal(true)
      } catch (err) {
        console.error('[Create] Direct limit check failed:', err)
      }
    }
    checkLimit()
  }, [])

  // CRITICAL: Cleanup polling interval on unmount to prevent memory leaks
  useEffect(() => {
    return () => {
      if (pollIntervalRef.current) {
        console.log('🧹 Cleanup: Clearing polling interval on unmount');
        clearInterval(pollIntervalRef.current);
        pollIntervalRef.current = null;
      }
    };
  }, []);

  // Check subscription status
  async function checkSubscriptionStatus() {
    try {
      setSubscriptionLoading(true)
      const token = getStoredToken()
      if (!token) {
        setHasActiveSubscription(false)
        setSubscriptionLoading(false)
        return
      }

      const response = await fetch(`${DIRECT_BACKEND_URL}/api/v1/subscription/status`, {
        headers: {
          'Authorization': `Bearer ${token}`,
          'Content-Type': 'application/json'
        }
      })

      // A check that FAILED is not the answer "no" (lib/createGate.ts): a
      // cold backend used to put "subscription needed — from RM5" over the
      // form of a merchant who had just signed up. Unknown stays null; the
      // backend refuses the build itself when there is no subscription.
      const data = await response.json().catch(() => null)
      const gate = subscriptionGate(response.ok, data)
      setHasActiveSubscription(gate === 'unknown' ? null : gate === 'yes')
      if (response.ok && data) {
        setCurrentTier((data.tier || data.plan_name || 'free').toLowerCase())
        setHasPublishTrial(['offered', 'active'].includes(data.publish_trial?.state))
      } else {
        console.error('[Create] Failed to get subscription status:', response.status)
      }
    } catch (error) {
      console.error('[Create] Error checking subscription:', error instanceof Error ? error.name : 'error')
      setHasActiveSubscription(null)
    } finally {
      setSubscriptionLoading(false)
    }
  }

  async function checkUser() {
    try {
      // First check for custom BinaApp token
      const customToken = getStoredToken()
      const customUser = await getCurrentUser()

      if (customToken && customUser) {
        console.log('[Create] ✅ Using custom BinaApp auth')
        // Create a mock user object compatible with Supabase User type
        const mockUser = {
          id: customUser.id,
          email: customUser.email,
          user_metadata: { full_name: customUser.full_name }
        } as unknown as User
        setUser(mockUser)
        setAuthLoading(false)
        // Check subscription status after user is authenticated
        await checkSubscriptionStatus()
        return
      }

      // Fallback to Supabase session
      if (!supabase) {
        setAuthLoading(false)
        return
      }

      const { data: { user } } = await supabase.auth.getUser()
      setUser(user)
    } catch (error) {
      console.error('Error checking user:', error)
    } finally {
      setAuthLoading(false)
    }
  }

  async function handleLogout() {
    try {
      // Clear custom BinaApp token
      await customSignOut()
      // Also clear Supabase session if available
      if (supabase) {
        await supabase.auth.signOut()
      }
      setUser(null)
      // A shared phone must not show the next person this shop's details.
      resetMerchantInputs()
      router.push('/')
    } catch (error) {
      console.error('Error logging out:', error)
    }
  }

  // Check if user can create a website (subscription limit check)
  async function checkWebsiteLimit({ failSoft = false }: { failSoft?: boolean } = {}): Promise<boolean> {
    try {
      const token = getStoredToken()
      if (!token) {
        // Not logged in - allow generation but block publishing later
        return true
      }

      const response = await fetch(`${API_BASE_URL}/api/v1/subscription/check-limit`, {
        method: 'POST',
        headers: {
          'Authorization': `Bearer ${token}`,
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({ action: 'create_website' })
      })

      const data = await response.json().catch(() => null)
      // Before a build, a check that failed is not "limit reached"
      // (lib/createGate.ts): /api/generate/start enforces the limit itself.
      const gate = websiteLimitGate(response.ok, data)
      if (gate === 'unknown' && failSoft) return true
      if (data === null) throw new Error('limit check unreadable')

      if (gate !== 'yes') {
        // Show limit reached modal
        setLimitModalData({
          resourceType: 'website',
          currentUsage: data?.current_usage || 0,
          limit: data?.limit ?? 0,
          canBuyAddon: data?.can_buy_addon || false,
          addonPrice: data?.addon_price
        })
        setShowLimitModal(true)
        return false
      }

      // Show warning if approaching limit
      if (data.limit && !data.unlimited && data.current_usage >= data.limit * 0.8) {
        setLimitWarning(tx.limitWarning(data.current_usage, data.limit))
      } else {
        setLimitWarning(null)
      }

      return true
    } catch (error) {
      console.error('[Create] Limit check error:', error instanceof Error ? error.name : 'error')
      if (failSoft) return true
      // Publishing stays strict: block when the limit check fails.
      setError(tx.limitCheckFailed)
      return false
    }
  }

  // NOTE: the pre-submit AI-image quota gate (checkAIImageLimit) was
  // removed: AI images are free-by-default now (glm-image), so the
  // frontend must never block or upsell the 'ai' image choice. The
  // backend remains the authority — it caps the per-site AI-image budget
  // server-side (FREE_AI_IMAGES_PER_SITE).

  // Handle when a limit is reached - show upgrade or addon modal
  const handleLimitReached = (limitData: {
    addon_option?: { type: string; label: string; price: number; is_recurring?: boolean };
    upgrade_options?: { tier: string; price: number }[];
  }) => {
    if (limitData.addon_option) {
      setSelectedAddon(limitData.addon_option)
      setShowAddonModal(true)
    } else if (limitData.upgrade_options && limitData.upgrade_options.length > 0) {
      setTargetTier(limitData.upgrade_options[0].tier)
      setShowUpgradeModal(true)
    }
  }

  // Show upgrade modal directly
  const showUpgrade = (tier: string = 'pro') => {
    setTargetTier(tier)
    setShowUpgradeModal(true)
  }

  // Show addon purchase modal
  const showAddonPurchase = (addon: { type: string; label: string; price: number; is_recurring?: boolean }) => {
    setSelectedAddon(addon)
    setShowAddonModal(true)
  }

  // Polls a generation job until it completes or fails. Shared by the
  // create flow and by a multi-style pick being refined into the full page.
  const startPolling = (jobId: string) => {
    // Give up on liveness, not on a fixed clock. A full pipeline run is
    // longer than the 10-minute cap this used to have, and the job that
    // hit it was still progressing when the page declared it dead — the
    // backend finished a minute later and the merchant never saw the
    // site. Now the page keeps polling while the job row keeps changing
    // (progress steps, or the backend heartbeat touching updated_at) and
    // stops only when the row has been silent for GENERATION_STALL_MS or
    // GENERATION_HARD_CAP_MS has passed. See lib/generationPoll.ts.
    const startedAt = Date.now();
    let liveness = initialLiveness(startedAt);
    let lastTickAt = startedAt;
    setGatePreview(null);
    setPreviewSeen(false);

    // CRITICAL: Store interval in ref so it can be cleared on retry
    pollIntervalRef.current = setInterval(async () => {
      // The verdict is reached at the END of the tick (see the finally
      // below), after this poll's answer is in. A phone that suspends the
      // page (screen off, app switched) fires the next tick minutes later;
      // judging first declared job 25bff45b stalled while the server had
      // it completed. The sleep is not silence, so the window restarts.
      const tickAt = Date.now();
      liveness = afterSleep(liveness, lastTickAt, tickAt);
      lastTickAt = tickAt;

      try {
        // Add cache-busting timestamp
        const statusResponse = await fetch(`${DIRECT_BACKEND_URL}/api/generate/status/${jobId}?t=${Date.now()}`);

        if (!statusResponse.ok) {
          console.warn('Status check failed, retrying...', statusResponse.status, statusResponse.statusText);
          return; // Continue polling
        }

        const statusData = await statusResponse.json();
        liveness = observePoll(liveness, statusData, Date.now());

        // DEBUG: Log full response details
        console.log('=== POLL RESPONSE ===');
        console.log('Status:', statusData.status);
        console.log('Progress:', statusData.progress);
        console.log('Polled at:', statusData.polled_at);
        console.log('DB updated_at:', statusData.updated_at);
        console.log('Has variants:', statusData.variants?.length || 0);
        console.log('Has HTML:', statusData.html?.length || 0);
        console.log('=====================');

        // Update progress bar
        const newProgress = statusData.progress || 0;
        setProgress(newProgress);
        setEarlyPreview(readEarlyPreview(statusData));

        // STALE PROGRESS DETECTION: warn if progress has not changed for 40 polls
        // (2 minutes). One AI image takes ~80s, so 30s of the same number is
        // normal; giving up is the liveness check above, not this banner.
        if (newProgress === lastProgress && newProgress > 0 && newProgress < 100) {
          staleCheckRef.current += 1;
          if (staleCheckRef.current >= 40 && !staleWarning) {
            console.warn(`⚠️ Progress stuck at ${newProgress}% for ${staleCheckRef.current * 3} seconds`);
            setStaleWarning(true);
          }
        } else {
          staleCheckRef.current = 0;
          setStaleWarning(false);
          setLastProgress(newProgress);
          setLastProgressUpdate(new Date());
        }

        if (statusData.status === 'completed') {
          if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
          pollIntervalRef.current = null;
          console.log('✅ Generation complete!');
          const imagesLate = readImagesLate(statusData);
          stopLateImagesRef.current?.();
          stopLateImagesRef.current = null;
          if (imagesLate > 0 && statusData.html && !(statusData.variants?.length > 0)) {
            toast(imagesLateText(language, imagesLate), { id: 'images-late', duration: 9000 });
            // The page on screen follows the stored one as pictures arrive
            // (unless the merchant has changed it here meanwhile).
            let shown: string = statusData.html;
            stopLateImagesRef.current = watchLateImages({
              initialHtml: shown,
              fetchStatus: async () => {
                const r = await fetch(`${DIRECT_BACKEND_URL}/api/generate/status/${jobId}?t=${Date.now()}`);
                return r.ok ? r.json() : null;
              },
              onHtml: (html) => {
                const before = shown;
                shown = html;
                setStyleVariations(prev => prev.map(v => (v.html === before ? { ...v, html } : v)));
                setGeneratedHtml(prev => (prev === before ? html : prev));
              },
            });
          }

          // Set progress to 100% FIRST (before hiding modal)
          setProgress(100);
          trackFunnel('preview_ready');

          // The visual gate's verdict + mobile screenshot (quality system,
          // stage 2) is the preview the merchant checks before publishing.
          setGatePreview(gatePreviewFromStatus(statusData));

          // Handle completed job - backend returns 'variants' not 'styles'
          if (statusData.variants?.length > 0) {
            // Map variants to styleVariations format
            const variations = statusData.variants.map((v: any) => ({
              style: v.style,
              html: v.html,
              preview_image: v.preview_image,
              thumbnail: v.thumbnail,
              social_preview: v.social_preview,
              name: v.name,
              description: v.description,
              plan: v.plan,
            }));
            if (refiningRef.current && variations.length > 0) {
              // The merchant already picked this direction: open the page.
              refiningRef.current = false;
              setStyleVariations(variations);
              setSelectedStyle(variations[0].style);
              setGeneratedHtml(variations[0].html);
            } else {
              setStyleVariations(variations);
              setSelectedStyle(null);
            }
            console.log(`✅ Loaded ${variations.length} style variations`);
          } else if (statusData.styles?.length > 0) {
            // Fallback for backwards compatibility
            setStyleVariations(statusData.styles);
            setSelectedStyle(null);
          } else if (statusData.html) {
            setStyleVariations([{ style: 'modern', html: statusData.html }]);
            setSelectedStyle(null);
          }

          // Hide loading modal AFTER setting progress to 100%
          setLoading(false);
        } else if (statusData.status === 'failed') {
          if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
          pollIntervalRef.current = null;
          clearPendingGeneration();
          setError(statusData.error || tx.buildFailedDefault);
          // Keep loading=true so the modal stays open with retry button
          // User can click Cancel or Try Again in the modal
        }
        // If status is still 'processing', continue polling
      } catch (pollError: any) {
        console.warn('Poll error:', pollError);
        // Continue polling on error
      } finally {
        // Still polling (a completed or failed job has cleared the interval
        // above)? Then decide, with this poll's answer already folded in.
        if (pollIntervalRef.current) {
          const verdict = pollVerdict(liveness, startedAt, Date.now());
          if (verdict !== 'continue') {
            clearInterval(pollIntervalRef.current);
            pollIntervalRef.current = null;
            setError(pollGiveUpMessage(verdict, liveness, jobId));
            console.error(`❌ Generation ${verdict} - Job: ${jobId}, Progress: ${liveness.progress}%, elapsed: ${Math.round((Date.now() - startedAt) / 1000)}s`);
            // Keep loading=true so the modal stays open with retry button
          }
        }
      }
    }, GENERATION_POLL_INTERVAL_MS);
  };

  // Resume a build this merchant started before a reload or a discarded
  // tab. Runs once, after sign-in is known, and only on an idle page.
  const resumeChecked = useRef(false)
  useEffect(() => {
    if (resumeChecked.current || authLoading || !user?.id) return
    resumeChecked.current = true
    if (currentJobId || loading || styleVariations.length > 0 || generatedHtml) return
    const pending = loadPendingGeneration(user.id)
    if (!pending) return
    let cancelled = false
    ;(async () => {
      try {
        const res = await fetch(`${DIRECT_BACKEND_URL}/api/generate/status/${pending.jobId}?t=${Date.now()}`)
        if (cancelled) return
        if (res.status === 404) {
          clearPendingGeneration()
          return
        }
        const data = res.ok ? await res.json() : null
        if (cancelled) return
        if (data?.status === 'failed') {
          clearPendingGeneration()
          return
        }
        if (pending.businessName) setBusinessName(prev => prev || pending.businessName || '')
        if (pending.description) setDescription(prev => prev || pending.description || '')
        if (pending.businessType) {
          setBusinessType(prev => (prev === 'auto' ? (pending.businessType as typeof prev) : prev))
        }
        setError('')
        setProgress(typeof data?.progress === 'number' ? data.progress : 0)
        setBuildKind(pending.kind ?? 'full')
        setBuildStartedAt(pending.startedAt || null)
        setCurrentJobId(pending.jobId)
        setLoading(true)
        toast.success(
          data?.status === 'completed'
            ? tx.resumeReady
            : tx.resumeRunning,
        )
        startPolling(pending.jobId)
      } catch {
        // Offline for a moment: leave it remembered for the next visit.
      }
    })()
    return () => { cancelled = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authLoading, user?.id])

  // Say what is missing at the field itself, and put the cursor there.
  const togglePaymentMethod = (id: 'cod' | 'qr') => {
    setPaymentMethods(prev => ({ ...prev, [id]: !prev[id] }))
    if (id === 'cod') setCodTouched(true)
  }

  const failField = (field: 'name' | 'story' | 'whatsapp', message: string, inputId: string) => {
    setError('')
    setFieldError({ field, message })
    const el = document.getElementById(inputId)
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    el?.focus({ preventScroll: true })
  }

  // One-tap example: ordinary text in the name and story boxes, for the
  // merchant to change. Nothing is locked and nothing is sent. The
  // WhatsApp box is left alone — see CREATE_EXAMPLES.
  const fillExample = (example: CreateExample) => {
    const typedOwn = (businessName.trim() || description.trim())
      && !CREATE_EXAMPLES[language].some(ex => ex.name === businessName && ex.story === description)
    setExampleUndo(typedOwn ? { name: businessName, story: description } : null)
    setBusinessName(example.name)
    setDescription(example.story)
    setFieldError(null)
    toast(whatsappNumber.trim() ? tx.exampleFilled : `${tx.exampleFilled} ${tx.exampleWhatsappHint}`, { id: 'cr-example', duration: 6000 })
    setTimeout(() => (document.getElementById('cr-business-name') as HTMLInputElement | null)?.select(), 0)
  }

  // The menu box in the first view: its lines become menu rows, then the
  // build starts by itself once the rows are in state.
  const addMenuAndGenerate = () => {
    if (importMenuPasteText(menuPasteText).length === 0) {
      toast.error(tx.needMenuNone)
      return
    }
    setMenuPasteText('')
    setMenuNudge(false)
    generateAfterMenu.current = true
  }
  useEffect(() => {
    if (!generateAfterMenu.current) return
    generateAfterMenu.current = false
    void handleGenerate()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [uploadedImages.gallery])

  const handleGenerate = async (opts?: { skipListening?: boolean; descriptionOverride?: string; locationResolution?: Record<string, 'story' | 'address'> } | unknown) => {
    // The button passes its click event; only a plain options object counts.
    const o = (opts && typeof opts === 'object' && !('nativeEvent' in (opts as object)))
      ? (opts as { skipListening?: boolean; descriptionOverride?: string; locationResolution?: Record<string, 'story' | 'address'> })
      : {}
    const finalDescription = (o.descriptionOverride ?? description)
    const resolvedLocation = o.locationResolution ?? locationResolution
    trackFunnel('generate_clicked')
    setFieldError(null)
    setNeedAccount(false)

    // The button is never greyed out: a merchant who presses it is told
    // what is missing, at the field, and the cursor is put there. (It used
    // to be disabled with no word of why until name and story were in.)
    // The backend refuses a site with no name and no way to reach the shop,
    // so these stop here rather than after a wait.
    if (!businessName.trim()) {
      trackFunnel('stop_name')
      failField('name', tx.needName, 'cr-business-name')
      return
    }
    if (finalDescription.trim().length < DESC_MIN) {
      trackFunnel('stop_story')
      failField('story', tx.needStory, 'cr-description')
      return
    }
    // The number is only sent when the WhatsApp button is on (it is, unless
    // switched off in Tetapan lanjutan) — then the server decides.
    if (selectedFeatures.whatsapp) {
      const problem = whatsappProblem(whatsappNumber)
      if (problem) {
        if (problem === 'empty') trackFunnel('stop_whatsapp_missing')
        else trackFunnel('stop_whatsapp_invalid')
        failField('whatsapp', problem === 'empty' ? tx.needWhatsapp : tx.badWhatsapp, 'cr-whatsapp')
        return
      }
    }

    // Hard block if already at limit (checked on page load)
    if (isAtLimit) {
      trackFunnel('stop_site_limit')
      setShowLimitModal(true)
      return
    }

    // A restaurant with no items gets a page built from the prose — that
    // is where invented dishes and prices come from. Generate is BLOCKED,
    // not confirmed: the page cannot be good without the menu.
    const blocked = generateBlockedReason(
      uploadedImages.gallery.filter(r => (r.name || '').trim()).length, businessType, finalDescription,
    )
    if (blocked) {
      // The menu box opens right here, in the first view. What is already
      // typed in it is taken, and the build carries on by itself.
      if (menuPasteText.trim() && importMenuPasteText(menuPasteText).length > 0) {
        setMenuPasteText('')
        setMenuNudge(false)
        generateAfterMenu.current = true
        return
      }
      trackFunnel('stop_menu')
      setError('')
      setMenuNudge(true)
      setTimeout(() => {
        document.getElementById('cr-menu-nudge')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
        document.getElementById('cr-menu-nudge-input')?.focus({ preventScroll: true })
      }, 50)
      return
    }
    setMenuNudge(false)

    // Building needs an account. The form is already saved on this device
    // (lib/createDraft.ts), so signing up loses nothing.
    if (!user) {
      if (authLoading) {
        trackFunnel('stop_account_loading')
      } else {
        trackFunnel('stop_signed_out')
        setNeedAccount(true)
        setTimeout(() => document.getElementById('cr-need-account')?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50)
      }
      return
    }

    // Check if user has active subscription
    if (hasActiveSubscription === false) {
      setError(tx.needSubscription)
      trackFunnel('stop_no_plan')
      // Show upgrade modal
      setTargetTier('starter')
      setShowUpgradeModal(true)
      return
    }

    // Check subscription limits before generating
    const canCreate = await checkWebsiteLimit({ failSoft: true })
    if (!canCreate) {
      trackFunnel('stop_site_limit')
      return // Modal will be shown by checkWebsiteLimit
    }

    // AI listening: below 40% brief completeness the designer asks its
    // follow-up questions first (pure server-side check, no model call).
    if (!o.skipListening) {
      try {
        const listenRes = await fetch(`${DIRECT_BACKEND_URL}/api/generate/listen`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            description: finalDescription,
            business_name: businessName.trim(),
            business_type: businessType === 'auto' ? null : businessType,
            language,
            menu_items: uploadedImages.gallery.map(g => ({ name: (g.name || '').trim() })).filter(it => it.name),
            images: uploadedImages.hero ? [{ url: uploadedImages.hero, name: 'Hero Image' }] : [],
            whatsapp_number: selectedFeatures.whatsapp ? whatsappNumber.trim() : '',
            address: fullAddress || null,
            design_brief: designBrief || null,
          }),
        })
        if (listenRes.ok) {
          const listen = await listenRes.json()
          const conflicts: LocationConflict[] = Array.isArray(listen.location_conflicts) ? listen.location_conflicts : []
          const unresolved = conflicts.filter(c => !resolvedLocation[c.kind])
          if (unresolved.length > 0) {
            trackFunnel('stop_location')
            setLocationConflicts(unresolved)
            setShowLocationModal(true)
            return
          }
          if (Array.isArray(listen.questions) && listen.questions.length > 0) {
            trackFunnel('stop_questions')
            setListenQuestions(listen.questions)
            setListenAnswers(listen.questions.map(() => ''))
            setShowListening(true)
            return
          }
        }
      } catch (listenErr) {
        console.warn('AI listening skipped:', listenErr)
      }
    }

    // CRITICAL: Clear any existing polling interval to prevent stale job ID polling
    if (pollIntervalRef.current) {
      console.log('🧹 Clearing previous polling interval before starting new generation');
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
    // Clear old job ID and reset stale detection
    setCurrentJobId(null);
    setLastProgressUpdate(null);
    setLastProgress(0);
    setStaleWarning(false);
    staleCheckRef.current = 0;

    setLoading(true);
    setError('');
    setStyleVariations([]);
    setProgress(0);
    const kind: BuildKind = multiStyle && generatePreviews ? 'previews' : 'full';
    setBuildKind(kind);
    setBuildStartedAt(Date.now());
    setEarlyPreview(null);
    stopLateImagesRef.current?.();
    stopLateImagesRef.current = null;

    let buildStarted = false
    try {
      console.log('🚀 Starting async generation...');

      // Step 1: Start the job (returns immediately with job_id)
      // Prepare images array - combine hero and gallery images with metadata
      const galleryWithMetadata = uploadedImages.gallery.map(g => ({
        url: g.url,
        name: g.name || '',  // Ensure name is always a string
        price: normalizePriceInput(g.price)  // "24." → "24", "." → ""
      }));

      // Only rows that actually carry a URL are images. A row with a name
      // and a price but no photo is an ITEM, not an upload — it travels in
      // menu_items below. Counting those as uploads made
      // finalImageChoice flip to 'upload' the moment a merchant typed an
      // item name, silently overriding an explicit "Generate AI" pick and
      // leaving the site with no images at all.
      const uploadedGalleryImages = galleryWithMetadata.filter(g => !!g.url);
      const allImages = uploadedImages.hero
        ? [{ url: uploadedImages.hero, name: 'Hero Image' }, ...uploadedGalleryImages]
        : uploadedGalleryImages;

      // The merchant's items with their prices — the SOURCE OF TRUTH the
      // backend schema documents ("names and prices are rendered verbatim;
      // the generator may not rename, merge, round, or invent items").
      // These rows were collected by the UI and sent in the body, but the
      // generation endpoint read neither key, so every merchant's prices
      // were dropped and the model wrote "Atas permintaan" instead. A row
      // needs only a NAME — an item with no photo and no price is still the
      // merchant telling us what they sell.
      const menuItemsForGeneration = rowsForRequest(uploadedImages.gallery)
        .map(it => ({ name: it.name, price: normalizePriceInput(it.price), category: it.category }));

      // STRICT IMAGE CONTROL: Determine final image choice
      // If user uploaded images, force 'upload' mode
      // Otherwise, use the user's explicit selection
      const finalImageChoice = allImages.length > 0 ? 'upload' : imageChoice;
      console.log(`🖼️ Image Choice: ${finalImageChoice} (user selected: ${imageChoice}, has uploads: ${allImages.length > 0})`);

      // ===== COMPREHENSIVE DEBUG LOGGING =====
      console.log('==========================================');
      console.log('📤 SENDING TO BACKEND:');
      console.log('  🖼️ Image Choice:', finalImageChoice);
      console.log('  ✅ Features:', selectedFeatures);
      console.log('  📱 WhatsApp:', selectedFeatures.whatsapp);
      console.log('  🗺️ Google Map:', selectedFeatures.googleMap);
      console.log('  🚚 Delivery:', selectedFeatures.deliverySystem);
      console.log('  📧 Contact Form:', selectedFeatures.contactForm);
      console.log('  📱 Social Media:', selectedFeatures.socialMedia);
      console.log('==========================================');

      // The backend takes the merchant from this token, never from the
      // body's user_id/email (anyone could name anyone).
      const startToken = (await getApiAuthToken()) || getStoredToken()
      if (!startToken) {
        setError(tx.signInAgain)
        trackFunnel('stop_signed_out')
        setLoading(false)
        return
      }
      const startResponse = await fetch(`${DIRECT_BACKEND_URL}/api/generate/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${startToken}` },
        body: JSON.stringify({
          description: finalDescription,
          business_description: finalDescription,
          business_name: businessName.trim(),
          whatsapp_number: selectedFeatures.whatsapp ? whatsappNumber.trim() : '',
          language: language,
          user_id: user?.id || 'anonymous',
          email: user?.email,  // Pass user email for founder bypass
          images: allImages.length > 0 ? allImages : undefined,  // Send uploaded images with names
          gallery_metadata: uploadedImages.gallery,  // Pass full gallery metadata separately for AI context
          features: selectedFeatures,  // Pass selected features
          business_type: businessType === 'auto' ? null : businessType,  // Pass business type for dynamic categories
          // Merchant's own hero visual description — overrides the auto-built prompt.
          hero_image_prompt: heroImagePrompt.trim() || undefined,
          logo: logoUrl || undefined,
          menu_items: menuItemsForGeneration,
          // The merchant's own promotion line and customer testimonials:
          // rendered word for word, and absent when left empty.
          promo_text: promoForRequest(promoText),
          testimonials: testimonialsForRequest(testimonialRows),
          // STRICT IMAGE CONTROL: Send explicit image choice
          image_choice: finalImageChoice,
          color_mode: colorMode,
          // design_style + design_brief + design_freedom (Senior Designer mode)
          ...buildDesignPayload({ designBrief, designFreedom, designStyle }),
          // Template gallery: pass selected design template if any
          template_id: selectedTemplateId || undefined,
          // Location mismatch answer (Round 2): which side of a story/address
          // disagreement is right. The server refuses to generate without it.
          location_resolution: Object.keys(resolvedLocation).length > 0 ? resolvedLocation : undefined,
          // Multi-style preview: three design plans, three low-fidelity
          // previews; the pick is refined into the full page.
          multi_style: multiStyle && generatePreviews,
          // Hero video on → the plan's hero treatment is photo-full-bleed
          // and the video is the page-load moment.
          hero_video: heroVideoWanted,
          delivery: selectedFeatures.deliverySystem ? {
            area: deliveryArea,
            fee: deliveryFee,
            minimum: minimumOrder,
            hours: deliveryHours
          } : null,
          address: fullAddress || null,
          social_media: selectedFeatures.socialMedia ? {
            instagram: instagram,
            facebook: facebook,
            tiktok: tiktok
          } : null,
          payment: {
            cod: paymentMethods.cod,
            cod_explicit: codTouched,
            qr: paymentMethods.qr,
            qr_image: paymentQRPreview || null
          },
          fulfillment: {
            delivery: fulfillment.delivery,
            delivery_fee: fulfillment.deliveryFee,
            min_order: fulfillment.minOrder,
            delivery_area: fulfillment.deliveryArea,
            pickup: fulfillment.pickup,
            pickup_address: fulfillment.pickupAddress
          }
        }),
      });

      if (!startResponse.ok) {
        const errorData = await startResponse.json();
        if (startResponse.status === 401 || errorData.error === 'auth_required') {
          trackFunnel('stop_signed_out')
          setError(errorData.message || tx.signInAgain)
          setLoading(false)
          return
        }
        if (startResponse.status === 429 && (errorData.error === 'rate_limited' || errorData.error === 'too_many_running' || errorData.error === 'daily_build_limit')) {
          trackFunnel('stop_build_cap')
          setError(errorData.message || tx.tooManyBuilds)
          setLoading(false)
          return
        }
        // A different site was started while one is still building: say
        // so, rather than showing the first site as if it were this one.
        const stillBuilding = stillBuildingMessage(errorData, language)
        if (startResponse.status === 409 && stillBuilding) {
          trackFunnel('stop_build_cap')
          setError(stillBuilding)
          setLoading(false)
          return
        }
        if (startResponse.status === 409 && errorData.error === 'location_conflict' && Array.isArray(errorData.location_conflicts)) {
          trackFunnel('stop_location')
          setLocationConflicts(errorData.location_conflicts)
          setShowLocationModal(true)
          setLoading(false)
          return
        }

        // Handle subscription limit reached from backend
        if (startResponse.status === 403 && errorData.error === 'subscription_limit_reached') {
          trackFunnel('stop_site_limit')
          setLimitModalData({
            resourceType: 'website',
            currentUsage: errorData.current_usage || 0,
            limit: errorData.limit ?? 0,
            canBuyAddon: errorData.can_buy_addon || false,
            addonPrice: errorData.addon_price
          })
          setShowLimitModal(true)
          setLoading(false)
          return
        }

        // The backend refuses to name a site by fallback — see
        // services/business_identity.py. Send the merchant back to the field
        // rather than showing a generic failure.
        if (errorData.error === 'business_name_required') {
          trackFunnel('stop_name')
          setLoading(false)
          failField('name', errorData.message || tx.needName, 'cr-business-name')
          return
        }
        // No way for a customer to reach the shop: the server's own
        // sentence, shown at the WhatsApp box.
        if (errorData.error === 'contact_method_required') {
          trackFunnel('stop_whatsapp_missing')
          setLoading(false)
          failField('whatsapp', errorData.message || tx.needWhatsapp, 'cr-whatsapp')
          return
        }

        // Check if content was blocked
        if (errorData.blocked || errorData.detail?.includes('tidak dibenarkan') || errorData.detail?.includes('mencurigakan')) {
          throw new Error(errorData.detail || tx.contentBlocked);
        }
        // `message` is the sentence written for the merchant ("Harga '24.'
        // untuk 'Lamb Chop' tidak sah…"); `error` is the code ("invalid_price").
        // The modal used to show the code.
        throw new Error(errorData.message || errorData.detail || errorData.error || tx.buildFailedDefault);
      }

      const startData = await startResponse.json();
      const jobId = startData.job_id;
      buildStarted = true
      trackFunnel('generate_started')

      // CRITICAL: Store job ID in state so we track which job we're polling
      setCurrentJobId(jobId);
      console.log('✅ Job started:', jobId, '- Stored in state');
      // Survive a reload or a tab the phone discarded (see lib/pendingGeneration.ts).
      if (user?.id) {
        savePendingGeneration({
          jobId,
          userId: user.id,
          startedAt: Date.now(),
          businessName: businessName.trim(),
          description: finalDescription,
          businessType,
          kind,
        })
      }

      // The hero video is made NOW, alongside the page, not after publish:
      // the photo, style and description are all known, and the page takes
      // minutes to build. By the time the merchant publishes the clip is
      // usually stored, and the publish carries it — no static hero for the
      // minutes a post-publish job used to take.
      void prepareHeroVideoEarly()

      // Step 2: Poll for results
      startPolling(jobId);

    } catch (err: any) {
      console.error('Generation error:', err);
      if (!buildStarted) trackFunnel('stop_error')
      setError(err.message || tx.buildConnection);
      // Keep loading=true so the modal stays open with retry button
      // User can click Cancel or Try Again in the modal
    }
  };

  const handleSelectVariation = async (variation: StyleVariation) => {
    // A multi-style preview carries its design plan: the pick starts a
    // fresh full-pipeline job (images, critique loop, widgets) on exactly
    // that plan. The preview HTML stays as the fallback if that fails.
    if (variation.plan && currentJobId) {
      try {
        setLoading(true)
        setError('')
        setProgress(0)
        setBuildKind('full')
        setBuildStartedAt(Date.now())
        refiningRef.current = true
        const refineToken = (await getApiAuthToken()) || getStoredToken()
        const res = await fetch(`${DIRECT_BACKEND_URL}/api/generate/refine`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...(refineToken ? { Authorization: `Bearer ${refineToken}` } : {}) },
          body: JSON.stringify({ job_id: currentJobId, style: variation.style }),
        })
        const data = await res.json()
        if (res.ok && data.job_id) {
          setCurrentJobId(data.job_id)
          if (user?.id) {
            savePendingGeneration({
              jobId: data.job_id,
              userId: user.id,
              startedAt: Date.now(),
              businessName: businessName.trim(),
              description,
              businessType,
              kind: 'full',
            })
          }
          startPolling(data.job_id)
          return
        }
        console.warn('Refine did not start, using the preview as is:', data)
      } catch (refineErr) {
        console.warn('Refine failed, using the preview as is:', refineErr)
      }
      refiningRef.current = false
      setLoading(false)
    }
    setSelectedStyle(variation.style)
    setGeneratedHtml(variation.html)
  }

  const handleBackToVariations = () => {
    setSelectedStyle(null)
    setGeneratedHtml('')
  }

  const handleShare = async () => {
    const currentVariation = styleVariations.find(v => v.style === selectedStyle)
    if (navigator.share && currentVariation) {
      try {
        await navigator.share({
          title: projectName || tx.shareDefaultName,
          text: tx.shareText,
          url: publishedUrl || window.location.href
        })
      } catch (err) {
        console.log('Share cancelled or failed:', err)
      }
    } else {
      const shareUrl = publishedUrl || window.location.href
      navigator.clipboard.writeText(shareUrl)
      toast.success(tx.linkCopied)
    }
  }

  const handleShareSocial = (platform: string) => {
    const url = publishedUrl || window.location.href
    const text = tx.shareText
    
    const shareUrls = {
      facebook: `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(url)}`,
      twitter: `https://twitter.com/intent/tweet?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`,
      whatsapp: `https://wa.me/?text=${encodeURIComponent(text + ' ' + url)}`,
      linkedin: `https://www.linkedin.com/sharing/share-offsite/?url=${encodeURIComponent(url)}`
    }
    
    const shareUrl = shareUrls[platform as keyof typeof shareUrls]
    if (shareUrl) {
      window.open(shareUrl, '_blank', 'width=600,height=400')
    }
  }

  // The page as it is actually served, when there is one. Three sources, in
  // order of how true they are, and a console line for every fallback — the
  // first version of this fell back silently and an export taken ten
  // minutes after the clip landed still had no <video> (bji), with nothing
  // to say why.
  //   1. The live subdomain itself: the one copy that carries every
  //      serve-time change. Needs no auth; the middleware allows the app's
  //      origin to read it.
  //   2. The website row via the API: what the hero-video write-back updates.
  //   3. generatedHtml: the generation-time copy held in this component.
  const looksLikeTheSite = (html: string) =>
    /<html[\s>]/i.test(html) && /<body[\s>]/i.test(html) && html.length > 2000
  // Which of the three the export actually used, and why it stopped there.
  // Three rounds of "the download has no video" were reported with no way to
  // tell WHICH step failed, because the only record was a console line nobody
  // had open — and the first branch below did not even write one. The answer
  // now travels with the file (see exportStamp) and is said out loud.
  type ExportSource = { html: string; source: 'live' | 'row' | 'state'; reason: string }

  // Run 1 site B exported `source=state fallback=site not published yet` five
  // minutes after the site went live: publishedUrl was empty, so neither the
  // live page nor the API row was ever tried. Only handlePublish's own success
  // path sets it, and the site had reached production some other way. So the
  // address is derived from the subdomain the merchant typed when state does
  // not have it — and a derived page is only accepted once it proves to be
  // theirs, because a subdomain in a text box is not proof of ownership.
  const liveUrlCandidate = () => {
    if (publishedUrl) return { url: publishedUrl, derived: false }
    const slug = subdomain.toLowerCase().replace(/[^a-z0-9-]/g, '')
    if (slug.length < 2) return null
    return { url: siteUrl(slug, siteDomain), derived: true }
  }

  const isOurSite = (html: string) => {
    const name = businessName.trim()
    if (!name) return false
    return html.toLowerCase().includes(name.toLowerCase())
  }

  const fetchLiveHtml = async (): Promise<ExportSource> => {
    const id = publishedWebsiteIdRef.current
    const candidate = liveUrlCandidate()
    let reason = ''

    if (!candidate) {
      reason = 'no published address and no subdomain typed'
      console.warn(`[binaapp export] ${reason}; using the generation-time copy`)
      return { html: generatedHtml, source: 'state', reason }
    }
    if (candidate.derived) {
      console.warn(
        `[binaapp export] publishedUrl was empty (website id ${id ? 'present' : 'missing'});` +
        ` trying ${candidate.url} from the typed subdomain`
      )
    }

    try {
      const res = await fetch(candidate.url, { cache: 'no-store', mode: 'cors' })
      if (res.ok) {
        const html = await res.text()
        if (looksLikeTheSite(html) && (!candidate.derived || isOurSite(html))) {
          return { html, source: 'live', reason: candidate.derived ? 'address derived from the subdomain' : '' }
        }
        reason = candidate.derived && looksLikeTheSite(html)
          ? 'the page on that subdomain is not this site'
          : `live page did not look like the site (${html.length} bytes)`
      } else {
        reason = `live page responded ${res.status}`
      }
    } catch (err) {
      reason = `live page fetch failed (${err instanceof Error ? err.message : 'unknown'})`
    }
    console.warn(`[binaapp export] ${reason}; trying the API row`)

    if (!id) {
      reason = `${reason}; no website id for the API row`
      console.warn(`[binaapp export] ${reason}; using the generation-time copy`)
      return { html: generatedHtml, source: 'state', reason }
    }

    try {
      let accessToken = (await ensureValidToken()) || getStoredToken()
      if (!accessToken && supabase) {
        const { data: { session } } = await supabase.auth.getSession()
        accessToken = session?.access_token ?? null
      }
      const res = await fetch(`${API_BASE_URL}/api/v1/websites/${id}`, {
        headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
      })
      if (res.ok) {
        const data = await res.json()
        if (typeof data?.html_content === 'string' && data.html_content.trim()) {
          return { html: data.html_content, source: 'row', reason }
        }
        reason = `${reason}; API row has no html_content`
      } else {
        reason = `${reason}; API row responded ${res.status}`
      }
    } catch (err) {
      reason = `${reason}; API row fetch failed (${err instanceof Error ? err.message : 'unknown'})`
    }
    console.warn(`[binaapp export] ${reason}; using the generation-time copy`)
    return { html: generatedHtml, source: 'state', reason }
  }

  // The exported file says where it came from. A merchant never reads it; the
  // next person holding a download with no hero video does, and it tells them
  // in one grep what a console they did not open would have.
  const exportStamp = ({ source, reason }: ExportSource) =>
    `\n<!-- binaapp export: source=${source} at=${new Date().toISOString()}` +
    `${reason ? ` fallback=${reason.replace(/--+/g, '-')}` : ''} -->\n`

  const warnIfNotLive = (picked: ExportSource) => {
    if (picked.source === 'live') return
    toast(
      picked.source === 'row'
        ? tx.exportFromSaved
        : tx.exportFromLocal,
      { icon: '⚠️' }
    )
  }

  const handleDownload = async () => {
    const picked = await fetchLiveHtml()
    warnIfNotLive(picked)
    const blob = new Blob([picked.html + exportStamp(picked)], { type: 'text/html' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'website.html'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }

  const handleCopyHtml = async () => {
    const picked = await fetchLiveHtml()
    warnIfNotLive(picked)
    navigator.clipboard.writeText(picked.html + exportStamp(picked))
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  const handlePublish = async (options?: { replaceExisting?: boolean }) => {
    const replaceExisting = options?.replaceExisting === true
    trackFunnel('publish_clicked')
    if (!replaceExisting) setSubdomainConflict(null)
    if (!subdomain || !projectName) {
      setError(tx.publishNeedFields)
      return
    }

    // Validate subdomain before publishing
    const cleanSubdomain = subdomain.toLowerCase().replace(/[^a-z0-9-]/g, '')
    const validationError = validateSubdomain(cleanSubdomain, tx)
    if (validationError) {
      setError(validationError)
      setSubdomainError(validationError)
      return
    }

    setError('')

    if (!user) {
      setError(tx.publishNeedLogin)
      return
    }

    // Persist the typed project name + subdomain onto the pre-payment draft
    // BEFORE any payment divert. For a free user the free-tier gate below sends
    // them to the upgrade flow without ever calling /api/publish, so without
    // this the name/subdomain would be lost and post-payment promotion would
    // fall back to the AI-derived name + a regenerated slug. Best-effort: a
    // failure here must never block publish/payment (the values are re-sent on
    // the paid /api/publish path anyway).
    try {
      let intentToken = (await ensureValidToken()) || getStoredToken()
      if (!intentToken && supabase) {
        const { data: { session } } = await supabase.auth.getSession()
        intentToken = session?.access_token || null
      }
      if (intentToken) {
        console.log('📝 publish-intent: saving', { project_name: projectName, subdomain: cleanSubdomain })
        const intentRes = await fetch(`${API_BASE_URL}/api/draft/publish-intent`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${intentToken}`,
          },
          body: JSON.stringify({
            project_name: projectName,
            subdomain: cleanSubdomain,
            site_domain: siteDomain,
          }),
        })
        console.log('📝 publish-intent: response', intentRes.status, await intentRes.clone().json().catch(() => null))
      } else {
        console.warn('📝 publish-intent: no auth token, skipping')
      }
    } catch (intentErr) {
      console.warn('publish-intent save failed (continuing):', intentErr)
    }

    // Free-tier gate: free plan can't publish to a subdomain.
    // Uses currentTier already populated by checkSubscriptionStatus().
    // Guarded by !subscriptionLoading so a slow status fetch doesn't
    // misfire on paid users (race: default currentTier is 'free').
    // Backend 403 'subscription_required' catches the race case below.
    if (!subscriptionLoading && currentTier === 'free' && !hasPublishTrial) {
      setShowPublishModal(false)
      setTargetTier('starter')
      setShowUpgradeModal(true)
      return
    }

    // Check subscription limits before publishing
    const canCreate = await checkWebsiteLimit()
    if (!canCreate) {
      setShowPublishModal(false)
      return // Modal will be shown by checkWebsiteLimit
    }

    // First try to get custom BinaApp token
    let accessToken = (await ensureValidToken()) || getStoredToken()

    // Fallback to Supabase session if no custom token
    if (!accessToken && supabase) {
      const { data: { session }, error: sessionError } = await supabase.auth.getSession()
      if (!sessionError && session?.access_token) {
        accessToken = session.access_token
      }
    }

    if (!accessToken) {
      setError(tx.publishLoginAgain)
      return
    }
    setPublishing(true)

    try {
      // Provide backend with stable website id + delivery/menu context (for widget + DB rows)
      const websiteId =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID()
          : `${Date.now()}-${Math.random().toString(16).slice(2)}`

      // Every named row — not only the photographed ones. The backend stores
      // these on the website (menu_items + categories) so a regeneration
      // starts from the same menu; a text-only item used to vanish here.
      const menuItemsForDelivery = rowsForRequest(uploadedImages?.gallery || [])
        .map(it => ({
          name: it.name,
          image_url: it.image_url || null,
          price: it.price ? parseFloat(normalizePriceInput(it.price)) : null,
          category: it.category || null,
        }))

      const response = await fetch(`${API_BASE_URL}/api/publish`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({
          html_content: generatedHtml,
          subdomain: cleanSubdomain,
          site_domain: siteDomain,
          project_name: projectName,
          user_id: user?.id || 'demo-user',
          website_id: websiteId,
          // Only ever true after the merchant has read which site is live on
          // this subdomain and said to replace it.
          replace_existing: replaceExisting,
          // Persist the original AI prompt so the editor's regenerate
          // flow can reuse it (migration 039). Without this the websites
          // row lands with description=null and the editor can't offer
          // "leave blank to reuse" — see PR for description-persistence-bug.
          description: description,
          business_name: businessName.trim(),
          business_type: businessType === 'auto' ? null : businessType,
          hero_image_prompt: heroImagePrompt.trim() || undefined,
          // The clip prepared while the page generated: publish puts it on
          // the page it uploads, so the site is live with its video.
          hero_video_job_id:
            preparedHeroVideoJobId.current || restoredHeroVideoJobId.current || undefined,
          // Geocoded at publish so the map shows a pin, not a region.
          address: fullAddress || null,
          features: selectedFeatures,
          delivery: selectedFeatures.deliverySystem ? {
            area: deliveryArea,
            fee: deliveryFee,
            minimum: minimumOrder,
            hours: deliveryHours
          } : null,
          menu_items: menuItemsForDelivery,
          payment: {
            cod: paymentMethods.cod,
            cod_explicit: codTouched,
            qr: paymentMethods.qr,
            qr_image: paymentQRPreview || null
          },
          fulfillment: {
            delivery: fulfillment.delivery,
            delivery_fee: fulfillment.deliveryFee,
            min_order: fulfillment.minOrder,
            delivery_area: fulfillment.deliveryArea,
            pickup: fulfillment.pickup,
            pickup_address: fulfillment.pickupAddress
          }
        })
      })

      if (!response.ok) {
        const errorData = await response.json()

        // A live site already answers on this subdomain and it is not this
        // one. Publishing used to replace it silently, and the first site
        // stopped existing; the merchant now decides.
        if (response.status === 409 && errorData.error === 'subdomain_in_use') {
          setSubdomainConflict({
            subdomain: errorData.subdomain || cleanSubdomain,
            existingName: errorData.existing_business_name || '',
          })
          setError('')
          return
        }

        // Handle subscription limit reached from backend enforcement
        if (response.status === 403 && (errorData.error === 'subscription_limit_reached' || errorData.error === 'limit_reached')) {
          setLimitModalData({
            resourceType: 'website',
            currentUsage: errorData.current_usage || 0,
            limit: errorData.limit ?? 0,
            canBuyAddon: errorData.can_buy_addon || false,
            addonPrice: errorData.addon_price
          })
          setShowLimitModal(true)
          setShowPublishModal(false)
          return
        }

        // Backend free-tier gate (catches race where currentTier hadn't loaded)
        if (response.status === 403 && errorData.error === 'subscription_required') {
          setShowPublishModal(false)
          setTargetTier(errorData.required_plan || 'starter')
          setShowUpgradeModal(true)
          return
        }

        // Email verification gate: publishing requires a verified email.
        // Send the user to the verification page, then back to /create.
        if (
          response.status === 403 &&
          (errorData.error === 'email_not_verified' ||
            response.headers.get('X-Email-Verification-Required') === 'true')
        ) {
          setShowPublishModal(false)
          toast.error(
            errorData.message ||
              tx.publishVerifyFirst
          )
          const params = new URLSearchParams()
          if (user?.email) params.set('email', user.email)
          params.set('redirect', '/create')
          router.push(`/verify-email?${params.toString()}`)
          return
        }

        throw new Error(errorData.detail || errorData.message || tx.publishFailed)
      }

      const data = await response.json()
      const publishedWebsiteUrl = data.url
      // The id the row ACTUALLY has. It is only the one we generated above
      // for a brand-new site: when the merchant publishes to a subdomain
      // they already own, /api/publish updates that existing row and keeps
      // its id, so the client-side uuid never exists in the database.
      // Generating the hero video against the client id in that case was a
      // guaranteed 404 — the clip silently never started.
      const publishedWebsiteId: string = data.website_id || websiteId
      publishedWebsiteIdRef.current = publishedWebsiteId

      // Backend publish now upserts `websites` + delivery tables (service role),
      // so we no longer duplicate inserts from the client.
      toast.success(tx.publishDone)

      setPublishedUrl(publishedWebsiteUrl)
      setShowPublishModal(false)
      clearMenuRows()
      clearCreateDraft()
      clearPendingGeneration()

      // The website row now exists — the hero video can be generated against it.
      heroVideoWebsiteId.current = publishedWebsiteId
      const heroVideoOutcome = (data.hero_video || null) as PublishHeroVideoOutcome | null
      if (heroVideoOutcome?.status === 'applied') {
        // The prepared clip went live IN this publish. Nothing to wait for.
        rememberPreparedHeroVideoJob(null)
        if (heroVideoOutcome.html_content) setGeneratedHtml(heroVideoOutcome.html_content)
        setHeroVideoJob({
          job_id: heroVideoOutcome.job_id || heroVideoJob?.job_id || '',
          status: 'completed',
          error: null,
          video_url: heroVideoJob?.video_url ?? null,
          poster_url: heroVideoJob?.poster_url ?? null,
          applied: true,
          live_site_updated: true,
          elapsed_seconds: heroVideoJob?.elapsed_seconds ?? 0,
          message: heroVideoOutcome.message,
        })
        toast.success(tx.videoWithSite)
      } else if (heroVideoOutcome?.status === 'pending' && heroVideoOutcome.job_id) {
        // Still rendering when we published: the server attached the site
        // and applies the clip the moment it lands. Just watch it.
        toast(tx.videoAlmost)
        void followHeroVideoAfterPublish(publishedWebsiteId, heroVideoOutcome.job_id, accessToken)
      } else if (heroVideoWanted && heroVideoOptions && heroVideoAccess && !heroVideoAccess.allowed) {
        // No free access and no credit: the job would be refused (402).
        // Say so here; the editor sells the credit and generates in place.
        toast(tx.videoNeedsCredit)
      } else if (heroVideoWanted && heroVideoOptions) {
        // No prepared clip to claim (it failed, expired, or the server
        // forgot it): make one against the published site, as before. The
        // server drives the job to completion itself, so this is true even
        // if the merchant leaves this page.
        rememberPreparedHeroVideoJob(null)
        toast(tx.videoRunning)
        void launchHeroVideo(publishedWebsiteId, accessToken)
      }
    } catch (err: any) {
      setError(err.message || tx.publishFailedRetry)
    } finally {
      setPublishing(false)
    }
  }

  /**
   * Start the hero-video job for a freshly published site and follow it to
   * the end. Never blocks publishing: called fire-and-forget after the
   * publish succeeds. The poll that completes the job returns the patched
   * page, which replaces the preview so what the merchant sees matches the
   * live site.
   */
  /** The terminal job, reported the same way whichever path delivered it. */
  const reportHeroVideoOutcome = (done: HeroVideoJob) => {
    if (done.status === 'completed') {
      if (done.html_content) setGeneratedHtml(done.html_content)
      toast.success(done.message || tx.videoInstalled)
    } else {
      const msg = heroVideoJobErrorMessage(done.error)
      setHeroVideoError(msg)
      toast.error(msg)
    }
  }

  const launchHeroVideo = async (websiteId: string, token: string | null) => {
    heroVideoWebsiteId.current = websiteId
    setHeroVideoError(null)
    setHeroVideoJob(null)
    try {
      const done = await runHeroVideoJob(
        websiteId,
        {
          style: heroVideoStyle,
          prompt: heroVideoPrompt.trim() || undefined,
          // The merchant's own hero photo. Without it the clip was pure
          // text-to-video — a shop they've never been to, laid over the
          // photo of the one they own.
          image_url: uploadedImages.hero || undefined,
        },
        token,
        {
          onUpdate: setHeroVideoJob,
          shouldStop: () => heroVideoStopped.current,
          getToken: async () => (await getApiAuthToken()) || token,
        }
      )
      if (done) reportHeroVideoOutcome(done)
    } catch (err) {
      const msg = err instanceof Error ? err.message : tx.videoFailed
      setHeroVideoError(msg)
      toast.error(msg)
    }
  }

  /**
   * Start the hero video the moment generation starts, against no site.
   * Everything the clip needs is on the form already; the page takes
   * minutes to build, so the clip is usually `ready` before the merchant
   * has finished reviewing it, and /api/publish puts it on the page it
   * uploads. Never blocks generation, never surfaces as an error: if it
   * fails, publish simply falls back to the post-publish job.
   */
  const prepareHeroVideoEarly = async () => {
    if (!heroVideoWanted || !heroVideoOptions || !heroVideoAccess?.allowed) return
    if (preparedHeroVideoJobId.current) return
    setHeroVideoError(null)
    const token = (await getApiAuthToken()) || getStoredToken()
    try {
      const done = await runPreparedHeroVideoJob(
        {
          style: heroVideoStyle,
          prompt: heroVideoPrompt.trim() || undefined,
          image_url: uploadedImages.hero || undefined,
          business_name: projectName.trim() || undefined,
          business_type: businessType === 'auto' ? undefined : businessType,
          description: description,
          hero_image_prompt: heroImagePrompt.trim() || undefined,
        },
        token,
        {
          onUpdate: (job) => {
            rememberPreparedHeroVideoJob(job.job_id)
            setHeroVideoJob(job)
          },
          shouldStop: () => heroVideoStopped.current,
          getToken: async () => (await getApiAuthToken()) || token,
        }
      )
      if (done && done.status === 'failed') {
        console.warn('🎬 prepared hero video failed; publish will start a fresh one', done.error)
        rememberPreparedHeroVideoJob(null)
        setHeroVideoJob(null)
      }
    } catch (err) {
      console.warn('🎬 prepared hero video not started; publish will start a fresh one', err)
      rememberPreparedHeroVideoJob(null)
      setHeroVideoJob(null)
    }
  }

  /** Watch a prepared job the publish attached to the new site. */
  const followHeroVideoAfterPublish = async (websiteId: string, jobId: string, token: string | null) => {
    heroVideoWebsiteId.current = websiteId
    setHeroVideoError(null)
    try {
      const done = await followPublishedHeroVideoJob(websiteId, jobId, token, {
        onUpdate: setHeroVideoJob,
        shouldStop: () => heroVideoStopped.current,
        getToken: async () => (await getApiAuthToken()) || token,
      })
      rememberPreparedHeroVideoJob(null)
      if (done) reportHeroVideoOutcome(done)
    } catch (err) {
      const msg = err instanceof Error ? err.message : tx.videoFailed
      setHeroVideoError(msg)
      toast.error(msg)
    }
  }

  const retryHeroVideo = async () => {
    const websiteId = heroVideoWebsiteId.current
    if (!websiteId) return
    const token = (await getApiAuthToken()) || getStoredToken()
    void launchHeroVideo(websiteId, token)
  }

  // ── Step bar of "Tetapan lanjutan" ──
  // `done` is only a hint for the chips — handleGenerate and the backend
  // remain the authority.
  const stepDone: Record<CreateStepId, boolean> = {
    jenis: businessType !== 'auto',
    menu: uploadedImages.gallery.some(g => (g.name || '').trim()),
    features: Object.values(selectedFeatures).some(Boolean),
    bayaran: paymentMethods.cod || paymentMethods.qr,
    rupa: false,
    hero: !!uploadedImages.hero,
  }
  const scrollToStep = (id: CreateStepId) => {
    setActiveStep(id)
    document.getElementById(`cr-step-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const formVisible = !generatedHtml && styleVariations.length === 0
  useEffect(() => {
    if (!formVisible || typeof IntersectionObserver === 'undefined') return
    const sections = Array.from(document.querySelectorAll<HTMLElement>('.cr-sec'))
    if (!sections.length) return
    const io = new IntersectionObserver((entries) => {
      const top = entries.filter(e => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0]
      if (top) setActiveStep(top.target.id.replace('cr-step-', '') as CreateStepId)
    }, { rootMargin: '-130px 0px -55% 0px' })
    sections.forEach(el => io.observe(el))
    return () => io.disconnect()
  }, [formVisible, advancedOpen])
  // Keep the active chip in view inside the horizontally scrolling bar.
  useEffect(() => {
    const chip = document.querySelector<HTMLElement>('.cr-step-chip.active')
    const bar = chip?.parentElement
    if (!chip || !bar) return
    bar.scrollTo({ left: chip.offsetLeft - bar.clientWidth / 2 + chip.clientWidth / 2, behavior: 'smooth' })
  }, [activeStep])

  return (
    <div className="bg-create grain font-geist" style={{ minHeight: '100vh', color: '#F5F5FA' }}>
      {/* ── Nav ── */}
      <nav style={{ position: 'sticky', top: 0, zIndex: 50, backdropFilter: 'blur(16px)', WebkitBackdropFilter: 'blur(16px)', background: 'rgba(5,5,12,.72)', borderBottom: '1px solid rgba(255,255,255,.06)' }}>
        <div className="shell-create" style={{ height: 64, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 28 }}>
            <Link href="/" style={{ display: 'flex', alignItems: 'center', gap: 10, textDecoration: 'none', color: 'inherit' }}>
              <div style={{ width: 28, height: 28, borderRadius: 8, background: 'linear-gradient(135deg, #6B5CFF, #4F3DFF)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 4px 16px rgba(79,61,255,.4), inset 0 1px 0 rgba(255,255,255,.2)', position: 'relative', overflow: 'hidden' }}>
                <Sparkles size={15} color="#fff" />
                <span style={{ position: 'absolute', top: 3, right: 3, width: 4, height: 4, borderRadius: '50%', background: '#C7FF3D', boxShadow: '0 0 6px #C7FF3D' }} />
              </div>
              <span style={{ fontSize: 17, fontWeight: 700, letterSpacing: '-0.025em' }}>binaapp</span>
            </Link>
            <div className="hidden sm:flex" style={{ gap: 4, fontSize: 14 }}>
              <span style={{ padding: '8px 12px', borderRadius: 8, color: '#F5F5FA', background: 'rgba(255,255,255,.05)', fontWeight: 500 }}>{tx.navCreate}</span>
              <Link href="/dashboard" style={{ padding: '8px 12px', borderRadius: 8, color: '#86869A', textDecoration: 'none' }}>{tx.navMySites}</Link>
              <Link href="/create/templates" style={{ padding: '8px 12px', borderRadius: 8, color: '#86869A', textDecoration: 'none' }}>
                {selectedTemplateId ? tx.navTemplateChosen(selectedTemplateId.replace(/_/g, ' ')) : tx.navTemplates}
              </Link>
              <Link href="/dashboard/billing" style={{ padding: '8px 12px', borderRadius: 8, color: '#86869A', textDecoration: 'none' }}>{tx.navPricing}</Link>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <div
              className="pill pill-volt"
              role="button"
              tabIndex={0}
              title={tx.langToggleTitle}
              aria-label={tx.langToggleTitle}
              data-testid="language-toggle"
              style={{ cursor: 'pointer', padding: '4px 10px', fontSize: 10 }}
              onClick={() => setLanguage(language === 'ms' ? 'en' : 'ms')}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setLanguage(language === 'ms' ? 'en' : 'ms') } }}
            >
              <span className="led" /> {language === 'ms' ? 'BM' : 'EN'}
            </div>
            {!authLoading && (
              user ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <button
                    onClick={handleLogout}
                    style={{ padding: '8px 10px', fontSize: 12, background: 'rgba(255,255,255,.04)', border: '1px solid rgba(255,255,255,.08)', borderRadius: 8, color: '#B8B8C8', cursor: 'pointer', whiteSpace: 'nowrap' }}
                  >
                    {tx.navLogout}
                  </button>
                  <Link href="/profile" style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '4px 10px 4px 4px', background: 'rgba(255,255,255,.04)', border: '1px solid rgba(255,255,255,.08)', borderRadius: 999, textDecoration: 'none', color: 'inherit' }}>
                    <div style={{ width: 26, height: 26, borderRadius: '50%', background: 'linear-gradient(135deg, #C7FF3D, #4F3DFF)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 12, fontWeight: 700, color: '#05050C' }}>
                      {(user.email?.[0] || 'U').toUpperCase()}
                    </div>
                    <span className="cr-nav-username" style={{ fontSize: 13, color: '#B8B8C8' }}>{user.user_metadata?.full_name || user.email?.split('@')[0] || tx.navUserFallback}</span>
                  </Link>
                </div>
              ) : (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <Link href="/login" style={{ padding: '8px 12px', fontSize: 13, color: '#86869A', textDecoration: 'none' }}>{tx.navLogin}</Link>
                  <Link href="/register" className="cr-btn" style={{ padding: '8px 14px', fontSize: 13, background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff', textDecoration: 'none', borderRadius: 12, boxShadow: '0 0 0 1px rgba(107,92,255,.5), 0 1px 0 rgba(255,255,255,.18) inset, 0 8px 24px rgba(79,61,255,.35)' }}>
                    {tx.navRegister}
                  </Link>
                </div>
              )
            )}
          </div>
        </div>
      </nav>

      <main className="shell-create cr-main" style={{ paddingTop: 32, paddingBottom: 80, position: 'relative', zIndex: 2 }}>
        {/* ── Limit Reached Banner (top-level, always visible) ── */}
        {isAtLimit && (
          <div className="banner-accent float-in" style={{ background: 'linear-gradient(90deg, rgba(255,176,32,.06), transparent)', border: '1px solid rgba(255,176,32,.22)' }}>
            <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#FFB020', boxShadow: '0 0 14px #FFB020' }} />
            <div style={{ width: 36, height: 36, borderRadius: 10, background: 'rgba(255,176,32,.1)', border: '1px solid rgba(255,176,32,.3)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#FFB020', flexShrink: 0 }}>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="M13 2 4 14h7l-2 8 9-12h-7l2-8Z"/></svg>
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA' }}>{tx.limitReachedTitle}</div>
              <div style={{ fontSize: 12, color: '#86869A', marginTop: 2 }}>{tx.limitReachedBody}</div>
            </div>
            <Link href="/dashboard/billing" style={{ height: 32, fontSize: 12, padding: '0 12px', display: 'inline-flex', alignItems: 'center', borderRadius: 8, background: 'rgba(255,255,255,.04)', border: '1px solid rgba(255,176,32,.4)', color: '#F5F5FA', textDecoration: 'none', cursor: 'pointer', whiteSpace: 'nowrap' }}>
              {tx.upgrade}
            </Link>
          </div>
        )}

        {!generatedHtml && styleVariations.length === 0 ? (
          <div className="cr-single">
            {/* Subscription Required Banner */}
            {!subscriptionLoading && hasActiveSubscription === false && user && (
              <div className="banner-accent float-in" style={{ background: 'linear-gradient(90deg, rgba(199,255,61,.06), transparent)', border: '1px solid rgba(199,255,61,.22)' }}>
                <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#C7FF3D', boxShadow: '0 0 14px #C7FF3D' }} />
                <div style={{ width: 36, height: 36, borderRadius: 10, background: 'rgba(199,255,61,.1)', border: '1px solid rgba(199,255,61,.3)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#C7FF3D', flexShrink: 0 }}>
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="m3 8 4 4 5-7 5 7 4-4v10H3z"/></svg>
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA' }}>{tx.subNeededTitle}</div>
                  <div style={{ fontSize: 12, color: '#86869A', marginTop: 2 }}>{tx.subNeededBody}</div>
                </div>
                <a href="/dashboard/billing" style={{ height: 32, fontSize: 12, padding: '0 12px', display: 'inline-flex', alignItems: 'center', borderRadius: 8, background: 'rgba(255,255,255,.04)', border: '1px solid rgba(199,255,61,.3)', color: '#F5F5FA', textDecoration: 'none', cursor: 'pointer', whiteSpace: 'nowrap' }}>
                  {tx.choosePlan}
                </a>
              </div>
            )}

            {/* Limit Warning Banner */}
            {limitWarning && (
              <div className="banner-accent float-in" style={{ background: 'linear-gradient(90deg, rgba(255,176,32,.06), transparent)', border: '1px solid rgba(255,176,32,.22)' }}>
                <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#FFB020', boxShadow: '0 0 14px #FFB020' }} />
                <div style={{ width: 36, height: 36, borderRadius: 10, background: 'rgba(255,176,32,.1)', border: '1px solid rgba(255,176,32,.3)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#FFB020', flexShrink: 0 }}>
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="M13 2 4 14h7l-2 8 9-12h-7l2-8Z"/></svg>
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA' }}>{limitWarning}</div>
                  <div style={{ fontSize: 12, color: '#86869A', marginTop: 2 }}>{tx.limitWarnBody}</div>
                </div>
                <a href="/dashboard/billing" style={{ height: 32, fontSize: 12, padding: '0 12px', display: 'inline-flex', alignItems: 'center', borderRadius: 8, background: 'rgba(255,255,255,.04)', border: '1px solid rgba(255,176,32,.3)', color: '#F5F5FA', textDecoration: 'none', cursor: 'pointer', whiteSpace: 'nowrap' }}>
                  {tx.upgrade}
                </a>
              </div>
            )}

            {/* ── First view: name, story, WhatsApp — then one button ── */}
            <section className="cr-card cr-card-hairline cr-first" data-testid="create-first-view">
              <div className="pill pill-volt">
                <span className="led" /> {tx.poweredBy}
              </div>
              <h1 className="cr-first-title">{tx.heroTitle}</h1>
              <p className="cr-first-lede">{tx.heroLede}</p>
              <div className="cr-examples" data-testid="create-examples">
                <span className="eyebrow">{tx.examplesLabel}</span>
                {CREATE_EXAMPLES[language].map((ex) => (
                  <button key={ex.id} type="button" className="chip" onClick={() => fillExample(ex)}>
                    <Sparkles size={12} /> {ex.label}
                  </button>
                ))}
              </div>
              {exampleUndo && (
                <div className="cr-draft-note">
                  <span>{tx.exampleFilled}</span>
                  <button
                    type="button"
                    className="cr-linkish"
                    onClick={() => { setBusinessName(exampleUndo.name); setDescription(exampleUndo.story); setExampleUndo(null) }}
                  >
                    {tx.exampleUndo}
                  </button>
                </div>
              )}
              {draftRestored && !exampleUndo && (
                <div className="cr-draft-note" data-testid="draft-restored">
                  <span>{tx.draftRestored}</span>
                  <button type="button" className="cr-linkish" onClick={resetMerchantInputs}>{tx.draftClear}</button>
                </div>
              )}

              <div className={'cr-field' + (fieldError?.field === 'name' ? ' invalid' : '')}>
                <label className="cr-field-label" htmlFor="cr-business-name"><span className="n">1</span>{tx.nameLabel}</label>
                <input
                  id="cr-business-name"
                  type="text"
                  required
                  maxLength={80}
                  // Chrome classifies a "business name" input as an
                  // organisation field and, on the first interaction, fills
                  // the WHOLE saved-address group around it — the address
                  // input further down included. That is the only mechanism
                  // that fills a controlled input and fires onChange without
                  // typing, and it is the best explanation for a blank
                  // address field publishing a merchant's own home address
                  // (bji). "off" alone is ignored for address groups; a
                  // non-standard token is not.
                  autoComplete="binaapp-no-autofill"
                  name="binaapp_business_name"
                  placeholder={tx.namePlaceholder}
                  className="cr-input"
                  value={businessName}
                  onChange={(e) => { setBusinessName(e.target.value.slice(0, 80)); if (fieldError?.field === 'name') setFieldError(null) }}
                  aria-invalid={fieldError?.field === 'name'}
                  onPaste={handleBusinessNamePaste}
                />
                {fieldError?.field === 'name' && <div id="cr-business-name-error" className="cr-field-error" role="alert">{fieldError.message}</div>}
              </div>

              <div className={'cr-field' + (fieldError?.field === 'story' ? ' invalid' : '')}>
                <label className="cr-field-label" htmlFor="cr-description"><span className="n">2</span>{tx.storyLabel}</label>
                <textarea
                  id="cr-description"
                  className="cr-input"
                  rows={5}
                  value={description}
                  onChange={(e) => { setDescription(e.target.value.slice(0, DESC_MAX)); if (fieldError?.field === 'story') setFieldError(null) }}
                  placeholder={tx.storyPlaceholder}
                  aria-invalid={fieldError?.field === 'story'}
                  aria-describedby="cr-description-help"
                />
                <div className="cr-field-foot">
                  <span id="cr-description-help" className="cr-field-help" style={{ marginTop: 0 }}>
                    {description.length >= DESC_MAX ? tx.storyAtMax(DESC_MAX)
                      : description.length > DESC_MAX - 500 ? tx.storyNearMax(DESC_MAX - description.length)
                      : tx.storyHelp}
                  </span>
                  {description.length > 0 && (
                    <span className="num" style={{ fontSize: 11, color: description.length > DESC_MAX - 500 ? '#FFB020' : '#5A5A6E' }}>
                      {tx.storyCount(description.length, DESC_MAX)}
                    </span>
                  )}
                </div>
                {fieldError?.field === 'story' && <div className="cr-field-error" role="alert">{fieldError.message}</div>}
                <VoiceStoryButton
                  language={language === 'ms' ? 'ms' : 'en'}
                  signedIn={!authLoading && !!user}
                  getToken={async () => (await getApiAuthToken()) || getStoredToken()}
                  onText={(spoken) => {
                    const next = appendTranscript(description, spoken, DESC_MAX)
                    setDescription(next.text)
                    return next.truncated
                  }}
                />
                <div className="cr-starters" data-testid="story-starters">
                  <span className="cr-starters-label">{tx.startersLabel}</span>
                  {STORY_STARTERS.map((st) => {
                    const t = st[language === 'ms' ? 'ms' : 'en']
                    const used = description.includes(t.text.trim())
                    return (
                      <button
                        key={st.id}
                        type="button"
                        className={'cr-starter' + (used ? ' used' : '')}
                        disabled={used || description.length + t.text.length > DESC_MAX}
                        onClick={() => {
                          const base = description.trimEnd()
                          const next = (base ? base + (/[.!?]$/.test(base) ? ' ' : '. ') : '') + t.text
                          setDescription(next.slice(0, DESC_MAX))
                          setTimeout(() => {
                            const el = document.getElementById('cr-description') as HTMLTextAreaElement | null
                            if (!el) return
                            el.focus()
                            el.setSelectionRange(el.value.length, el.value.length)
                            el.scrollTop = el.scrollHeight
                          }, 0)
                        }}
                      >
                        <span aria-hidden="true">{used ? '✓' : st.emoji}</span> {t.label}
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className={'cr-field' + (fieldError?.field === 'whatsapp' ? ' invalid' : '')}>
                <label className="cr-field-label" htmlFor="cr-whatsapp"><span className="n">3</span>{tx.whatsappLabel}</label>
                <input
                  id="cr-whatsapp"
                  type="tel"
                  inputMode="tel"
                  autoComplete="binaapp-no-autofill"
                  name="binaapp_whatsapp"
                  placeholder={tx.whatsappPlaceholder}
                  className="cr-input"
                  value={whatsappNumber}
                  onChange={(e) => { setWhatsappNumber(e.target.value.slice(0, 30)); if (fieldError?.field === 'whatsapp') setFieldError(null) }}
                  aria-invalid={fieldError?.field === 'whatsapp'}
                  aria-describedby="cr-whatsapp-help"
                />
                {fieldError?.field === 'whatsapp'
                  ? <div id="cr-whatsapp-help" className="cr-field-error" role="alert" data-testid="whatsapp-error">{fieldError.message}</div>
                  : <div id="cr-whatsapp-help" className="cr-field-help">{selectedFeatures.whatsapp ? tx.whatsappHelp : tx.whatsappOffNote}</div>}
              </div>

              {menuNudge && (
                <div id="cr-menu-nudge" className="cr-inline-card warn float-in" data-testid="menu-nudge">
                  <h4>{tx.needMenuTitle}</h4>
                  <p>{tx.needMenuBody}</p>
                  <textarea
                    id="cr-menu-nudge-input"
                    className="cr-input"
                    rows={4}
                    value={menuPasteText}
                    onChange={(e) => setMenuPasteText(e.target.value)}
                    placeholder={tx.needMenuPlaceholder}
                    style={{ fontSize: 16, marginBottom: 10, resize: 'vertical' }}
                  />
                  <div className="cr-inline-actions">
                    <button type="button" className="cr-btn" onClick={addMenuAndGenerate} style={{ background: '#C7FF3D', color: '#05050C' }}>{tx.needMenuAction}</button>
                  </div>
                </div>
              )}

              {needAccount && !user && (
                <div id="cr-need-account" className="cr-inline-card float-in" data-testid="need-account">
                  <h4>{tx.needAccountTitle}</h4>
                  <p>{tx.needAccountBody}</p>
                  <div className="cr-inline-actions">
                    <a href="/register?redirect=/create" className="cr-btn" style={{ background: '#C7FF3D', color: '#05050C', textDecoration: 'none' }}>{tx.needAccountRegister}</a>
                    <a href="/login?redirect=/create" className="cr-btn cr-btn-ghost" style={{ textDecoration: 'none' }}>{tx.needAccountLogin}</a>
                  </div>
                </div>
              )}

              {error && !loading && (
                <div className="cr-field-error" role="alert" data-testid="create-error" style={{ marginBottom: 12 }}>{error}</div>
              )}

              <div className="cr-go">
                <button type="button" onClick={handleGenerate} disabled={loading} className="cr-gen-btn" data-testid="generate-button">
                  <Sparkles size={18} /> {loading ? tx.generating : tx.generate}
                </button>
                <p className="cr-go-note">{!(user || authLoading) ? tx.generateNoteSignedOut : multiStyle && generatePreviews ? tx.generateNotePreviews : tx.generateNote}</p>
              </div>
            </section>

            {/* ── Tetapan lanjutan: everything else, optional, closed by default ── */}
            <button
              type="button"
              className="cr-adv-toggle"
              data-testid="advanced-toggle"
              aria-expanded={advancedOpen}
              aria-controls="cr-advanced"
              onClick={() => setAdvancedOpen(open => !open)}
            >
              <span style={{ minWidth: 0 }}>
                <span className="t">{tx.advancedTitle}</span><span className="o">{tx.advancedOptional}</span>
                <span className="s">{tx.advancedSummary}</span>
              </span>
              <ChevronDown size={18} className="chev" aria-hidden="true" />
            </button>

            {advancedOpen && (
            <div id="cr-advanced" className="cr-adv" data-testid="advanced-settings">
            <p className="cr-adv-intro">{tx.advancedIntro}</p>

            {/* Not Logged In Banner */}
            {!authLoading && !user && (
              <div className="banner-accent float-in" style={{ background: 'linear-gradient(90deg, rgba(63,184,255,.06), transparent)', border: '1px solid rgba(63,184,255,.22)' }}>
                <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#3FB8FF', boxShadow: '0 0 14px #3FB8FF' }} />
                <div style={{ width: 36, height: 36, borderRadius: 10, background: 'rgba(63,184,255,.1)', border: '1px solid rgba(63,184,255,.3)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#3FB8FF', flexShrink: 0 }}>
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 1 1 8 0v4"/></svg>
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA' }}>{tx.signedOutTitle}</div>
                  <div style={{ fontSize: 12, color: '#86869A', marginTop: 2 }}>{tx.signedOutBody}</div>
                </div>
                <a href="/login?redirect=/create" style={{ height: 32, fontSize: 12, padding: '0 12px', display: 'inline-flex', alignItems: 'center', borderRadius: 8, background: 'rgba(255,255,255,.04)', border: '1px solid rgba(63,184,255,.3)', color: '#F5F5FA', textDecoration: 'none', cursor: 'pointer', whiteSpace: 'nowrap' }}>
                  {tx.signedOutAction}
                </a>
              </div>
            )}

            {/* Step bar — jumps between the optional sections. */}
            <div className="cr-steps" role="navigation" aria-label={tx.stepsNavLabel}>
              {CREATE_STEPS.map((s, i) => {
                const done = stepDone[s.id]
                return (
                  <button
                    key={s.id}
                    type="button"
                    data-step-chip={s.id}
                    className={'cr-step-chip' + (activeStep === s.id ? ' active' : '') + (done ? ' done' : '')}
                    aria-current={activeStep === s.id ? 'step' : undefined}
                    onClick={() => scrollToStep(s.id)}
                  >
                    <span key={done ? 'done' : 'todo'} className="n">{done ? <Check size={11} strokeWidth={3} /> : i + 1}</span>
                    {tx[s.labelKey]}
                  </button>
                )
              })}
            </div>
            {/* ── 02 Apa jenis kedai anda? ── */}
            <section id="cr-step-jenis" className="cr-sec" style={{ marginBottom: 32 }}>
              <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 24, marginBottom: 20, flexWrap: 'wrap' }}>
                <div>
                  <div className="section-num" style={{ marginBottom: 10 }}>
                    <span className="dot" />{tx.secTypeEyebrow}
                  </div>
                  <h2 style={{ fontSize: 28, fontWeight: 700, letterSpacing: '-0.025em', margin: 0, color: '#F5F5FA', lineHeight: 1.1 }}>{tx.secTypeTitle}</h2>
                  <p style={{ color: '#86869A', fontSize: 14, margin: '8px 0 0', maxWidth: 540, lineHeight: 1.5 }}>{tx.secTypeBody}</p>
                </div>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexShrink: 0 }}>
                  <div
                    role="switch"
                    aria-checked={multiStyle}
                    tabIndex={0}
                    onClick={() => setMultiStyle(!multiStyle)}
                    onKeyDown={(e) => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); setMultiStyle(!multiStyle); } }}
                    className={'toggle ' + (multiStyle ? 'on' : '')}
                  />
                  <span style={{ fontSize: 13, color: '#B8B8C8' }}>
                    {tx.multiStyleToggle}
                    <span className="pill pill-indigo" style={{ marginLeft: 6, padding: '2px 7px' }}>
                      <span style={{ display: 'inline-flex', width: 10, height: 10 }}>
                        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="#C7FF3D" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M5.6 18.4l2.8-2.8M15.6 8.4l2.8-2.8"/></svg>
                      </span>
                      AI
                    </span>
                  </span>
                </div>
              </div>
              <div className="biz-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0,1fr))', gap: 12 }}>
                {([
                  { id: 'auto' as const, icon: '✨', label: tx.bizAuto, sub: tx.bizAutoSub, recommended: true },
                  { id: 'food' as const, icon: '🍜', label: tx.bizFood, sub: tx.bizFoodSub, recommended: false },
                  { id: 'clothing' as const, icon: '👗', label: tx.bizClothing, sub: tx.bizClothingSub, recommended: false },
                  { id: 'salon' as const, icon: '💇', label: tx.bizSalon, sub: tx.bizSalonSub, recommended: false },
                  { id: 'services' as const, icon: '🔧', label: tx.bizServices, sub: tx.bizServicesSub, recommended: false },
                  { id: 'bakery' as const, icon: '🥐', label: tx.bizBakery, sub: tx.bizBakerySub, recommended: false },
                  { id: 'general' as const, icon: '✦', label: tx.bizGeneral, sub: tx.bizGeneralSub, recommended: false }
                ]).map(type => (
                  <div
                    key={type.id}
                    onClick={() => setBusinessType(type.id)}
                    className={'opt ' + (businessType === type.id ? 'selected' : '')}
                    style={{ padding: 14, minHeight: 110, minWidth: 0 }}
                    data-biz-card
                  >
                    {type.recommended && (
                      <div className="pill pill-volt" style={{ position: 'absolute', top: 8, right: 8, padding: '2px 6px', fontSize: 9 }}>{tx.recommended}</div>
                    )}
                    <div className="cr-biz-ico" style={{ fontSize: 22, marginBottom: 10, filter: 'grayscale(.2)' }}>{type.icon}</div>
                    <div style={{ fontSize: 13, fontWeight: 600, color: '#F5F5FA', marginBottom: 3, lineHeight: 1.2 }}>{type.label}</div>
                    <div style={{ fontSize: 11, color: '#86869A', lineHeight: 1.35 }}>{type.sub}</div>
                  </div>
                ))}
              </div>
              <div style={{ fontSize: 12, color: '#5A5A6E', marginTop: 12 }}>
                {businessType === 'auto' && tx.bizHintAuto}
                {businessType === 'food' && tx.bizHintFood}
                {businessType === 'clothing' && tx.bizHintClothing}
                {businessType === 'salon' && tx.bizHintSalon}
                {businessType === 'services' && tx.bizHintServices}
                {businessType === 'bakery' && tx.bizHintBakery}
                {businessType === 'general' && tx.bizHintGeneral}
              </div>
              {multiStyle && (
                <label className="cr-check" style={{ marginTop: 14, padding: '10px 12px', background: 'rgba(255,255,255,.02)', border: '1px solid rgba(255,255,255,.04)', borderRadius: 10 }}>
                  <input
                    type="checkbox"
                    checked={generatePreviews}
                    onChange={(e) => setGeneratePreviews(e.target.checked)}
                  />
                  <span className="cr-check-box" />
                  <div>
                    <span style={{ fontSize: 13, fontWeight: 500, color: '#B8B8C8' }}>{tx.previewsCheck}</span>
                    <p style={{ fontSize: 12, color: '#5A5A6E', marginTop: 2 }}>{tx.previewsCheckSub}</p>
                  </div>
                </label>
              )}
            </section>

            {/* ── 03 Menu items ── */}
            <section id="cr-step-menu" className="cr-sec" style={{ marginBottom: 32 }}>
              <div style={{ marginBottom: 20 }}>
                <div className="section-num" style={{ marginBottom: 10 }}>
                  <span className="dot" />{tx.secMenuEyebrow}
                </div>
                <h2 style={{ fontSize: 28, fontWeight: 700, letterSpacing: '-0.025em', margin: 0, color: '#F5F5FA', lineHeight: 1.1 }}>{tx.secMenuTitle}</h2>
                <p style={{ color: '#86869A', fontSize: 14, margin: '8px 0 0', maxWidth: 540, lineHeight: 1.5 }}>{tx.secMenuBody}</p>
              </div>
              <div className="cr-card cr-card-hairline" style={{ padding: 20 }}>
                <div style={{ marginBottom: 16 }}>
                  <div className="eyebrow" style={{ marginBottom: 10 }}>{tx.imageSource}</div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 8 }}>
                    {(() => {
                      const uploadedCount = (uploadedImages.hero ? 1 : 0) + uploadedImages.gallery.filter(g => g.url).length
                      const sources = [
                        { id: 'ai' as const,     l: tx.imgAi, s: tx.imgAiSub, icon: <Sparkles size={16} />, badge: tx.free },
                        { id: 'upload' as const, l: tx.imgUpload, s: tx.imgUploadSub, icon: <Upload size={16} />, badge: uploadedCount > 0 ? tx.uploadedCount(uploadedCount) : '' },
                        { id: 'none' as const,   l: tx.imgNone,   s: tx.imgNoneSub, icon: <FileText size={16} />, badge: '' },
                      ]
                      return sources.map(s => (
                        <div
                          key={s.id}
                          className={'opt ' + (imageChoice === s.id ? 'selected' : '')}
                          onClick={() => setImageChoice(s.id)}
                          style={{ padding: '12px 14px', display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}
                        >
                          <div style={{ width: 32, height: 32, borderRadius: 8, background: 'rgba(255,255,255,.04)', border: '1px solid rgba(255,255,255,.08)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#B8B8C8', flexShrink: 0 }}>
                            {s.icon}
                          </div>
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontSize: 13, fontWeight: 500, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                              {s.l}
                              {s.badge && <span className="pill pill-volt" style={{ padding: '1px 6px', fontSize: 9 }}>{s.badge}</span>}
                            </div>
                            <div style={{ fontSize: 11, color: '#86869A', marginTop: 1 }}>{s.s}</div>
                          </div>
                        </div>
                      ))
                    })()}
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {(uploadedImages.gallery.length > 0 ? uploadedImages.gallery : [{ url: '', name: '', price: '' }]).map((it, i) => {
                    const showImg = menuPreviews[i] || it.url
                    const canRemove = uploadedImages.gallery.length > 0
                    return (
                      <div key={i} className="float-in menu-row" style={{ display: 'grid', gridTemplateColumns: '48px minmax(0,1fr) 128px 100px 32px', gap: 8, alignItems: 'center', padding: '8px 10px 8px 8px', background: '#0F0F1A', border: '1px solid rgba(255,255,255,.06)', borderRadius: 12 }}>
                        <div
                          onClick={() => document.getElementById(`v3-menu-upload-${i}`)?.click()}
                          style={{ width: 40, height: 40, borderRadius: 8, background: showImg ? '#000' : 'rgba(255,255,255,.04)', border: showImg ? '1px solid rgba(255,255,255,.08)' : '1px dashed rgba(255,255,255,.1)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#5A5A6E', cursor: 'pointer', overflow: 'hidden', position: 'relative' }}
                        >
                          {showImg ? (
                            <>
                              {/* eslint-disable-next-line @next/next/no-img-element */}
                              <img src={showImg} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                              {uploadingMenuIdx === i && (
                                <div style={{ position: 'absolute', inset: 0, background: 'rgba(5,5,12,.5)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                  <div style={{ width: 12, height: 12, border: '1.5px solid rgba(255,255,255,.25)', borderTopColor: '#C7FF3D', borderRadius: '50%', animation: 'spin .8s linear infinite' }} />
                                </div>
                              )}
                              {it.url && uploadingMenuIdx !== i && (
                                <>
                                  <div style={{ position: 'absolute', bottom: 0, left: 0, right: 0, height: 12, background: 'linear-gradient(180deg, transparent, rgba(5,5,12,.8))', display: 'flex', alignItems: 'flex-end', justifyContent: 'center', color: '#C7FF3D', fontSize: 9, fontWeight: 700, lineHeight: 1, paddingBottom: 1, pointerEvents: 'none' }}>✓</div>
                                  <button
                                    onClick={(e) => { e.stopPropagation(); clearMenuImage(i); }}
                                    type="button"
                                    aria-label={tx.removePhoto}
                                    style={{ position: 'absolute', top: 0, right: 0, width: 16, height: 16, borderRadius: '0 8px 0 4px', background: 'rgba(5,5,12,.8)', border: 0, color: '#F5F5FA', fontSize: 9, cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center' }}
                                  >✕</button>
                                </>
                              )}
                            </>
                          ) : (
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/></svg>
                          )}
                          <input id={`v3-menu-upload-${i}`} type="file" accept="image/png,image/jpeg,image/jpg,image/webp" onClick={guardUploadClick} onChange={handleMenuInputChange(i)} style={{ position: 'absolute', opacity: 0, width: 0, height: 0 }} />
                        </div>
                        <input
                          className="cr-input"
                          placeholder={tx.itemNamePlaceholder}
                          value={it.name}
                          onChange={(e) => updateMenuField(i, { name: e.target.value })}
                          style={{ background: 'transparent', border: '1px solid rgba(255,255,255,.04)', height: 40, padding: '0 12px', minWidth: 0, width: '100%' }}
                        />
                        <input
                          className="cr-input menu-row-category"
                          list="v3-menu-categories"
                          placeholder={tx.itemCategoryPlaceholder}
                          aria-label={tx.itemCategoryLabel}
                          value={it.category || ''}
                          onChange={(e) => updateMenuField(i, { category: e.target.value.slice(0, 60) })}
                          style={{ background: 'transparent', border: '1px solid rgba(255,255,255,.04)', height: 40, padding: '0 10px', minWidth: 0, width: '100%', fontSize: 12 }}
                        />
                        <div className="menu-row-price" style={{ position: 'relative', minWidth: 0 }}>
                          <span className="num" style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', fontSize: 11, color: '#5A5A6E', pointerEvents: 'none' }}>RM</span>
                          <input
                            className="cr-input"
                            placeholder="12.50"
                            inputMode="decimal"
                            pattern="[0-9]*[.,]?[0-9]{0,2}"
                            value={it.price}
                            // Round 2: a price is digits and at most two decimals. Letters
                            // never enter the field, so "RM25.oo" cannot be typed.
                            onChange={(e) => {
                              const cleaned = e.target.value.replace(/,/g, '.').replace(/[^0-9.]/g, '').replace(/(\..*)\./g, '$1').replace(/^(\d*\.\d{0,2}).*$/, '$1')
                              updateMenuField(i, { price: cleaned })
                            }}
                            style={{ background: 'transparent', border: '1px solid rgba(255,255,255,.04)', height: 40, padding: '0 10px 0 32px', fontFamily: "'Geist Mono', monospace", width: '100%', minWidth: 0 }}
                          />
                        </div>
                        <button
                          type="button"
                          onClick={() => removeMenuItemRow(i)}
                          aria-label={tx.removeItem}
                          className="cr-btn-icon menu-row-trash"
                          style={{ width: 32, height: 40, opacity: canRemove ? 1 : 0.35, cursor: canRemove ? 'pointer' : 'not-allowed' }}
                          disabled={!canRemove}
                          title={canRemove ? tx.removeThisItem : tx.addAnotherFirst}
                        >
                          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M5 6l1 14a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2l1-14"/></svg>
                        </button>
                      </div>
                    )
                  })}
                </div>
                <div style={{ fontSize: 12, color: '#86869A', lineHeight: 1.45, marginTop: 8 }}>
                  {tx.galleryNote}
                </div>
                {(() => {
                  const named = uploadedImages.gallery.filter(g => (g.name || '').trim()).length
                  const photoIdx = uploadedImages.gallery.findIndex(g => g.url && !(g.name || '').trim())
                  if (named > 0 || photoIdx < 0) return null
                  return (
                    <div className="banner-accent float-in" style={{ marginTop: 10, marginBottom: 0, background: 'linear-gradient(90deg, rgba(199,255,61,.06), transparent)', border: '1px solid rgba(199,255,61,.22)', display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                      <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#C7FF3D' }} />
                      <span style={{ fontSize: 13, color: '#DDFF7A', flex: 1, minWidth: 220 }}>{tx.menuBoardAsk}</span>
                      <button
                        type="button"
                        className="cr-btn"
                        disabled={readingMenuIdx !== null}
                        onClick={() => readMenuFromImage(photoIdx)}
                        style={{ background: '#C7FF3D', color: '#05050C', height: 34, padding: '0 12px', fontSize: 12 }}
                      >{readingMenuIdx !== null ? tx.reading : tx.readMenuFromPhoto}</button>
                    </div>
                  )
                })()}
                <datalist id="v3-menu-categories">
                  {categoriesOf(uploadedImages.gallery).map(c => <option key={c} value={c} />)}
                </datalist>
                {menuPasteOpen && (
                  <div className="float-in" style={{ marginTop: 10, padding: 12, background: '#0F0F1A', border: '1px solid rgba(199,255,61,.2)', borderRadius: 12 }}>
                    <div style={{ fontSize: 12, color: '#B8B8C8', marginBottom: 8 }}>
                      {tx.menuPasteHelp}
                      <code style={{ display: 'block', marginTop: 6, fontSize: 11, color: '#86869A', whiteSpace: 'pre-wrap' }}>{tx.menuPasteExample}</code>
                    </div>
                    <textarea
                      className="cr-input"
                      value={menuPasteText}
                      onChange={(e) => setMenuPasteText(e.target.value)}
                      rows={6}
                      placeholder={tx.menuPastePlaceholder}
                      style={{ width: '100%', minHeight: 120, padding: 10, fontSize: 13, fontFamily: "'Geist Mono', monospace", resize: 'vertical' }}
                    />
                    <div style={{ display: 'flex', gap: 8, marginTop: 8, justifyContent: 'flex-end' }}>
                      <button type="button" className="cr-btn cr-btn-ghost" onClick={() => { setMenuPasteOpen(false); setMenuPasteText('') }}>{tx.cancel}</button>
                      <button type="button" className="cr-btn" onClick={importMenuPaste} style={{ background: '#C7FF3D', color: '#05050C' }}>{tx.addItemsFromList}</button>
                    </div>
                  </div>
                )}
                {!menuPasteOpen && (
                  <button
                    type="button"
                    onClick={() => setMenuPasteOpen(true)}
                    style={{ marginTop: 10, width: '100%', padding: 10, background: 'transparent', border: '1px dashed rgba(255,255,255,.12)', borderRadius: 12, color: '#B8B8C8', fontSize: 12, cursor: 'pointer', fontFamily: "'Geist', 'Inter', -apple-system, sans-serif" }}
                  >
                    {tx.pasteMenuList}
                  </button>
                )}
                <button
                  type="button"
                  onClick={addMenuItemRow}
                  style={{ marginTop: 10, width: '100%', padding: 12, background: 'transparent', border: '1.5px dashed rgba(199,255,61,.25)', borderRadius: 12, color: '#C7FF3D', fontSize: 13, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 8, fontWeight: 500, fontFamily: "'Geist', 'Inter', -apple-system, sans-serif", transition: 'all 180ms' }}
                  onMouseEnter={(e) => { e.currentTarget.style.background = 'rgba(199,255,61,.04)'; e.currentTarget.style.borderColor = 'rgba(199,255,61,.4)'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; e.currentTarget.style.borderColor = 'rgba(199,255,61,.25)'; }}
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M12 5v14M5 12h14"/></svg>
                  {tx.addItem}
                </button>

                {(() => {
                  const filled = uploadedImages.gallery.filter(g => g.name || g.price || g.url).length
                  return filled > 0 ? (
                    <div className="num" style={{ marginTop: 10, fontSize: 11, color: '#5A5A6E', textAlign: 'center' }}>
                      {tx.itemsAdded(filled)}
                    </div>
                  ) : null
                })()}

                {imageChoice === 'upload' && uploadedImages.gallery.filter(g => g.url).length === 0 && !uploadedImages.hero && (
                  <div className="banner-accent float-in" style={{ marginTop: 14, marginBottom: 0, background: 'linear-gradient(90deg, rgba(255,176,32,.06), transparent)', border: '1px solid rgba(255,176,32,.22)' }}>
                    <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#FFB020' }} />
                    <span style={{ fontSize: 13, color: '#FFB020' }}>{tx.noPhotosYet}</span>
                  </div>
                )}
              </div>
            </section>

            {/* ── 04 Features yang anda nak ── */}
            <section id="cr-step-features" className="cr-sec" style={{ marginBottom: 32 }}>
              <div style={{ marginBottom: 20 }}>
                <div className="section-num" style={{ marginBottom: 10 }}>
                  <span className="dot" />{tx.secFeaturesEyebrow}
                </div>
                <h2 style={{ fontSize: 28, fontWeight: 700, letterSpacing: '-0.025em', margin: 0, color: '#F5F5FA', lineHeight: 1.1 }}>{tx.secFeaturesTitle}</h2>
                <p style={{ color: '#86869A', fontSize: 14, margin: '8px 0 0', maxWidth: 540, lineHeight: 1.5 }}>{tx.secFeaturesBody}</p>
              </div>
              <div className="features-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0,1fr))', gap: 12 }}>
                {(() => {
                  const WhatsAppIcon = ({ size = 16 }: { size?: number }) => (
                    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M21 11.5a8.4 8.4 0 0 1-1.2 4.4L21 21l-5.2-1.4a8.5 8.5 0 1 1 5.2-8.1Z" />
                      <path d="M8.5 9.5c.2 1 .8 2.2 1.7 3.1.9 1 2 1.5 3 1.7l1.2-1.1 2 .9c-.1.6-.5 1.2-1.1 1.5-1.4.7-3.7.2-5.6-1.7-1.8-1.8-2.4-4.2-1.7-5.6.3-.6.8-1 1.4-1.1l1 2-1 1.3Z" />
                    </svg>
                  )
                  const features = [
                    { key: 'whatsapp' as const,        label: tx.featWhatsapp,  sub: tx.featWhatsappSub, Icon: WhatsAppIcon, color: '#25D366' },
                    { key: 'googleMap' as const,       label: 'Google Maps',     sub: tx.featMapSub,     Icon: MapPin,       color: '#4F3DFF' },
                    { key: 'deliverySystem' as const,  label: tx.featDelivery,        sub: tx.featDeliverySub,       Icon: Truck,        color: '#FFB020' },
                    { key: 'contactForm' as const,     label: tx.featBooking, sub: tx.featBookingSub,      Icon: FileText,     color: '#3FB8FF' },
                    { key: 'socialMedia' as const,     label: tx.featSocial,    sub: tx.featSocialSub,        Icon: Share2,       color: '#FF5A5F' },
                    { key: 'priceList' as const,       label: tx.featPrices,   sub: tx.featPricesSub,       Icon: ListChecks,   color: '#C7FF3D' },
                  ]
                  return features.map(f => {
                    const on = selectedFeatures[f.key]
                    return (
                      <div
                        key={f.key}
                        role="checkbox"
                        aria-checked={on}
                        tabIndex={0}
                        className={'opt ' + (on ? 'selected' : '')}
                        onClick={() => setSelectedFeatures({ ...selectedFeatures, [f.key]: !on })}
                        onKeyDown={(e) => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); setSelectedFeatures({ ...selectedFeatures, [f.key]: !on }); } }}
                        style={{ padding: 14, display: 'flex', gap: 10, alignItems: 'flex-start', minWidth: 0 }}
                      >
                        <div style={{ width: 34, height: 34, borderRadius: 9, background: on ? 'rgba(79,61,255,.18)' : 'rgba(255,255,255,.04)', border: `1px solid ${on ? 'rgba(107,92,255,.4)' : 'rgba(255,255,255,.08)'}`, display: 'flex', alignItems: 'center', justifyContent: 'center', color: on ? '#BAB0FF' : f.color, flexShrink: 0 }}>
                          <f.Icon size={16} />
                        </div>
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 2, lineHeight: 1.25, wordBreak: 'break-word', color: '#F5F5FA' }}>{f.label}</div>
                          <div style={{ fontSize: 11, color: '#86869A', lineHeight: 1.35 }}>{f.sub}</div>
                        </div>
                        <div style={{ width: 16, height: 16, borderRadius: 4, border: `1.5px solid ${on ? '#6B5CFF' : 'rgba(255,255,255,.15)'}`, background: on ? '#4F3DFF' : 'transparent', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, marginTop: 2, color: '#fff' }}>
                          {on && <Check size={10} strokeWidth={3} />}
                        </div>
                      </div>
                    )
                  })
                })()}
              </div>
            </section>

            {/* Google Map expand */}
            {selectedFeatures.googleMap && (
              <div className="cr-sub-card float-in">
                <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA', marginBottom: 10 }}>📍 Google Map</div>
                <div>
                  <label style={{ display: 'block', fontSize: 12, color: '#86869A', marginBottom: 6 }}>{tx.fullAddress}</label>
                  <input
                    type="text"
                    autoComplete="binaapp-no-autofill"
                    name="binaapp_business_address"
                    placeholder={tx.fullAddressPlaceholder}
                    className="cr-input"
                    value={fullAddress}
                    onChange={(e) => setFullAddress(e.target.value)}
                  />
                  {addressLocalityConflict && (
                    <div role="alert" style={{ fontSize: 12, color: '#FFB020', marginTop: 8, lineHeight: 1.45 }}>
                      {tx.addrConflictA}{' '}<b>{addressLocalityConflict.address}</b>{tx.addrConflictB}{' '}<b>{addressLocalityConflict.story}</b>{tx.addrConflictC}
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* Social Media expand */}
            {selectedFeatures.socialMedia && (
              <div className="cr-sub-card float-in">
                <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA', marginBottom: 10 }}>{tx.socialTitle}</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <input type="text" placeholder={tx.igPlaceholder} className="cr-input" value={instagram} onChange={(e) => setInstagram(e.target.value)} />
                  <input type="text" placeholder={tx.fbPlaceholder} className="cr-input" value={facebook} onChange={(e) => setFacebook(e.target.value)} />
                  <input type="text" placeholder={tx.ttPlaceholder} className="cr-input" value={tiktok} onChange={(e) => setTiktok(e.target.value)} />
                </div>
              </div>
            )}

            {/* Promotion + testimonials: optional, shown word for word */}
            <div className="cr-sub-card float-in">
              <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA', marginBottom: 4 }}>
                {tx.promoTitle}{' '}<span style={{ fontSize: 12, fontWeight: 400, color: '#86869A' }}>{tx.optionalParen}</span>
              </div>
              <div style={{ fontSize: 12, color: '#86869A', lineHeight: 1.45, marginBottom: 12 }}>
                {tx.promoNote}
              </div>
              <label htmlFor="binaapp-promo-text" style={{ display: 'block', fontSize: 12, color: '#86869A', marginBottom: 6 }}>{tx.promoCurrent}</label>
              <input
                id="binaapp-promo-text"
                type="text"
                className="cr-input"
                placeholder={tx.promoPlaceholder}
                maxLength={PROMO_MAX_TEXT}
                value={promoText}
                onChange={(e) => setPromoText(e.target.value.slice(0, PROMO_MAX_TEXT))}
              />
              <div style={{ fontSize: 12, color: '#86869A', margin: '14px 0 6px' }}>{tx.testimonials}</div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {testimonialRows.map((row, i) => (
                  <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 8, padding: 10, border: '1px solid rgba(255,255,255,.08)', borderRadius: 12 }}>
                    <textarea
                      className="cr-input"
                      aria-label={tx.testimonialN(i + 1)}
                      placeholder={tx.testimonialPlaceholder}
                      rows={2}
                      maxLength={TESTIMONIAL_MAX_TEXT}
                      value={row.text}
                      onChange={(e) => updateTestimonialRow(i, { text: e.target.value.slice(0, TESTIMONIAL_MAX_TEXT) })}
                      style={{ resize: 'vertical', minHeight: 64, lineHeight: 1.45 }}
                    />
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                      <input
                        type="text"
                        className="cr-input"
                        aria-label={tx.customerNameN(i + 1)}
                        placeholder={tx.customerNamePlaceholder}
                        maxLength={TESTIMONIAL_MAX_NAME}
                        value={row.name}
                        onChange={(e) => updateTestimonialRow(i, { name: e.target.value.slice(0, TESTIMONIAL_MAX_NAME) })}
                        style={{ flex: '1 1 160px', minWidth: 0 }}
                      />
                      <select
                        className="cr-input"
                        aria-label={tx.starsN(i + 1)}
                        value={row.rating}
                        onChange={(e) => updateTestimonialRow(i, { rating: e.target.value })}
                        style={{ flex: '0 0 auto', width: 'auto' }}
                      >
                        <option value="">{tx.noStars}</option>
                        <option value="5">{tx.stars5}</option>
                        <option value="4">{tx.stars4}</option>
                        <option value="3">{tx.stars3}</option>
                        <option value="2">{tx.stars2}</option>
                        <option value="1">{tx.stars1}</option>
                      </select>
                      <button
                        type="button"
                        className="cr-btn"
                        onClick={() => setTestimonialRows(rows => rows.filter((_, j) => j !== i))}
                        style={{ padding: '8px 12px', fontSize: 12, background: 'rgba(255,255,255,.06)', color: '#F5F5FA' }}
                      >
                        {tx.remove}
                      </button>
                    </div>
                  </div>
                ))}
                {testimonialRows.length < TESTIMONIAL_MAX_ROWS && (
                  <button
                    type="button"
                    className="cr-btn"
                    onClick={() => setTestimonialRows(rows => [...rows, emptyTestimonialRow()])}
                    style={{ alignSelf: 'flex-start', padding: '8px 14px', fontSize: 13, background: 'rgba(255,255,255,.06)', color: '#F5F5FA' }}
                  >
                    {tx.addTestimonial}
                  </button>
                )}
              </div>
            </div>

            {/* Delivery Settings expand */}
            {selectedFeatures.deliverySystem && (
              <div className="cr-sub-card float-in">
                <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA', marginBottom: 10 }}>{tx.deliverySettings}</div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                  <div>
                    <label style={{ display: 'block', fontSize: 12, color: '#86869A', marginBottom: 6 }}>{tx.deliveryFee}</label>
                    <input type="number" placeholder="5.00" step="0.50" className="cr-input" value={fulfillment.deliveryFee} onChange={(e) => setFulfillment({...fulfillment, deliveryFee: e.target.value})} />
                  </div>
                  <div>
                    <label style={{ display: 'block', fontSize: 12, color: '#86869A', marginBottom: 6 }}>{tx.minOrder}</label>
                    <input type="number" placeholder="20.00" step="1" className="cr-input" value={fulfillment.minOrder} onChange={(e) => setFulfillment({...fulfillment, minOrder: e.target.value})} />
                  </div>
                  <div style={{ gridColumn: 'span 2' }}>
                    <label style={{ display: 'block', fontSize: 12, color: '#86869A', marginBottom: 6 }}>{tx.deliveryArea}</label>
                    <input type="text" placeholder={tx.deliveryAreaPlaceholder} className="cr-input" value={fulfillment.deliveryArea} onChange={(e) => setFulfillment({...fulfillment, deliveryArea: e.target.value})} />
                  </div>
                </div>

                {/* Self Pickup */}
                <div style={{ marginTop: 16, paddingTop: 16, borderTop: '1px solid rgba(255,255,255,.06)' }}>
                  <label className="cr-check">
                    <input type="checkbox" checked={fulfillment.pickup} onChange={(e) => setFulfillment({...fulfillment, pickup: e.target.checked})} />
                    <span className="cr-check-box" />
                    <span style={{ fontSize: 18 }}>🏪</span>
                    <div style={{ flex: 1 }}>
                      <span style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA', display: 'block' }}>{tx.selfPickup}</span>
                      <span style={{ fontSize: 12, color: '#5A5A6E', display: 'block' }}>{tx.selfPickupSub}</span>
                    </div>
                    <span style={{ fontSize: 12, fontWeight: 700, color: '#34D399' }}>{tx.free}</span>
                  </label>

                  {fulfillment.pickup && (
                    <div style={{ marginTop: 10, marginLeft: 32 }}>
                      <label style={{ display: 'block', fontSize: 12, color: '#86869A', marginBottom: 6 }}>{tx.pickupAddress}</label>
                      <input type="text" autoComplete="binaapp-no-autofill" name="binaapp_pickup_address" placeholder={tx.pickupAddressPlaceholder} className="cr-input" value={fulfillment.pickupAddress} onChange={(e) => setFulfillment({...fulfillment, pickupAddress: e.target.value})} />
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* ── 05 Cara terima bayaran ── */}
            <section id="cr-step-bayaran" className="cr-sec" style={{ marginBottom: 32 }}>
              <div style={{ marginBottom: 20 }}>
                <div className="section-num" style={{ marginBottom: 10 }}>
                  <span className="dot" />{tx.secPayEyebrow}
                </div>
                <h2 style={{ fontSize: 28, fontWeight: 700, letterSpacing: '-0.025em', margin: 0, color: '#F5F5FA', lineHeight: 1.1 }}>{tx.secPayTitle}</h2>
                <p style={{ color: '#86869A', fontSize: 14, margin: '8px 0 0', maxWidth: 540, lineHeight: 1.5 }}>{tx.secPayBody}</p>
              </div>
              <div className="payment-grid" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                {(() => {
                  const CashIcon = ({ size = 20 }: { size?: number }) => (
                    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                      <rect x="2" y="6" width="20" height="12" rx="2" />
                      <circle cx="12" cy="12" r="2.5" />
                      <path d="M6 10v.01M18 14v.01" />
                    </svg>
                  )
                  const QRIcon = ({ size = 20 }: { size?: number }) => (
                    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                      <rect x="3" y="3" width="7" height="7" rx="1" />
                      <rect x="14" y="3" width="7" height="7" rx="1" />
                      <rect x="3" y="14" width="7" height="7" rx="1" />
                      <path d="M14 14h3v3M21 14v3M14 21h3M21 17v4" />
                    </svg>
                  )
                  const methods = [
                    { id: 'cod' as const, l: tx.payCod, s: tx.payCodSub, Icon: CashIcon, recommended: false },
                    { id: 'qr'  as const, l: tx.payQr, s: tx.payQrSub, Icon: QRIcon, recommended: true },
                  ]
                  return methods.map(p => {
                    const on = paymentMethods[p.id]
                    return (
                      <div
                        key={p.id}
                        role="checkbox"
                        aria-checked={on}
                        tabIndex={0}
                        className={'opt ' + (on ? 'selected' : '')}
                        onClick={() => togglePaymentMethod(p.id)}
                        onKeyDown={(e) => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); togglePaymentMethod(p.id); } }}
                        style={{ padding: 18, display: 'flex', gap: 14, alignItems: 'center' }}
                      >
                        <div style={{ width: 44, height: 44, borderRadius: 10, background: 'rgba(255,255,255,.04)', border: '1px solid rgba(255,255,255,.08)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#B8B8C8', flexShrink: 0 }}>
                          <p.Icon size={20} />
                        </div>
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <div style={{ fontSize: 15, fontWeight: 600, color: '#F5F5FA' }}>{p.l}</div>
                            {p.recommended && <span className="pill pill-volt" style={{ padding: '2px 7px', fontSize: 9 }}>{tx.popular}</span>}
                          </div>
                          <div style={{ fontSize: 12, color: '#86869A', marginTop: 3 }}>{p.s}</div>
                        </div>
                        <div style={{ width: 16, height: 16, borderRadius: 4, border: `1.5px solid ${on ? '#6B5CFF' : 'rgba(255,255,255,.15)'}`, background: on ? '#4F3DFF' : 'transparent', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, color: '#fff' }}>
                          {on && <Check size={10} strokeWidth={3} />}
                        </div>
                      </div>
                    )
                  })
                })()}
              </div>

              {/* QR Upload (expand when QR enabled) */}
              {paymentMethods.qr && (
                <div className="cr-sub-card float-in" style={{ marginTop: 14 }}>
                  <div style={{ fontSize: 13, fontWeight: 500, color: '#B8B8C8', marginBottom: 10 }}>{tx.qrUploadTitle}</div>
                  <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start', flexWrap: 'wrap' }}>
                    <div style={{ width: 120, height: 120, border: '2px dashed rgba(255,255,255,.12)', borderRadius: 14, background: 'rgba(255,255,255,.02)', flexShrink: 0, overflow: 'hidden' }}>
                      <label style={{ cursor: 'pointer', width: '100%', height: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center' }}>
                        <input type="file" accept="image/*" style={{ display: 'none' }} onChange={handleQRUpload} />
                        {paymentQRPreview ? (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img src={paymentQRPreview} alt={tx.qrAlt} style={{ width: '100%', height: '100%', objectFit: 'contain', padding: 4, borderRadius: 12 }} />
                        ) : (
                          <>
                            <span style={{ fontSize: 28, marginBottom: 4 }}>📷</span>
                            <span style={{ fontSize: 11, color: '#5A5A6E' }}>{tx.qrUpload}</span>
                          </>
                        )}
                      </label>
                    </div>
                    <div style={{ flex: 1, minWidth: 200, fontSize: 13, color: '#86869A' }}>
                      <div style={{ fontSize: 13, fontWeight: 500, color: '#B8B8C8', marginBottom: 8 }}>{tx.qrHowTitle}</div>
                      <ol style={{ listStyleType: 'decimal', paddingLeft: 16, display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <li>{tx.qrHow1}</li>
                        <li>{tx.qrHow2}</li>
                        <li>{tx.qrHow3}</li>
                        <li>{tx.qrHow4}</li>
                      </ol>
                    </div>
                  </div>
                </div>
              )}
            </section>

            {/* ── 06 Bahasa & Tema ── */}
            <section id="cr-step-rupa" className="cr-sec" style={{ marginBottom: 32 }}>
              <div style={{ marginBottom: 20 }}>
                <div className="section-num" style={{ marginBottom: 10 }}>
                  <span className="dot" />{tx.secLookEyebrow}{' '}<span className="cr-optional">{tx.optionalPill}</span>
                </div>
                <h2 style={{ fontSize: 28, fontWeight: 700, letterSpacing: '-0.025em', margin: 0, color: '#F5F5FA', lineHeight: 1.1 }}>{tx.secLookTitle}</h2>
                <p style={{ color: '#86869A', fontSize: 14, margin: '8px 0 0', maxWidth: 540, lineHeight: 1.5 }}>{tx.secLookBody}</p>
              </div>
              <div className="basics-grid" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
                <div className="cr-card cr-card-hairline" style={{ padding: 18, minWidth: 0 }}>
                  <div className="eyebrow" style={{ marginBottom: 12 }}>{tx.siteLanguage}</div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <div
                      className={'opt ' + (language === 'ms' ? 'selected' : '')}
                      onClick={() => setLanguage('ms')}
                      style={{ flex: 1, padding: '12px 10px', minWidth: 0 }}
                    >
                      <div style={{ fontSize: 13, fontWeight: 600, color: '#F5F5FA', lineHeight: 1.2, wordBreak: 'break-word' }}>Bahasa Malaysia</div>
                      <div style={{ fontSize: 11, color: '#86869A', marginTop: 3 }}>{tx.langDefault}</div>
                    </div>
                    <div
                      className={'opt ' + (language === 'en' ? 'selected' : '')}
                      onClick={() => setLanguage('en')}
                      style={{ flex: 1, padding: '12px 10px', minWidth: 0 }}
                    >
                      <div style={{ fontSize: 13, fontWeight: 600, color: '#F5F5FA', lineHeight: 1.2, wordBreak: 'break-word' }}>English</div>
                      <div style={{ fontSize: 11, color: '#86869A', marginTop: 3 }}>{tx.langTourists}</div>
                    </div>
                  </div>
                </div>
                <div className="cr-card cr-card-hairline" style={{ padding: 18, minWidth: 0 }}>
                  <div className="eyebrow" style={{ marginBottom: 12 }}>{tx.colorTheme}</div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <div
                      className={'opt ' + (colorMode === 'light' ? 'selected' : '')}
                      onClick={() => setColorMode('light')}
                      style={{ flex: 1, padding: 0, minWidth: 0, overflow: 'hidden' }}
                    >
                      <div style={{ height: 48, background: 'linear-gradient(135deg,#F7F7FA,#EEEEF3)', borderRadius: '13px 13px 0 0' }} />
                      <div style={{ padding: '10px 10px' }}>
                        <div style={{ fontSize: 13, fontWeight: 600, color: '#F5F5FA' }}>{tx.themeLight}</div>
                        <div style={{ fontSize: 11, color: '#86869A', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{tx.themeLightSub}</div>
                      </div>
                    </div>
                    <div
                      className={'opt ' + (colorMode === 'dark' ? 'selected' : '')}
                      onClick={() => setColorMode('dark')}
                      style={{ flex: 1, padding: 0, minWidth: 0, overflow: 'hidden' }}
                    >
                      <div style={{ height: 48, background: 'linear-gradient(135deg,#1F1F2A,#0B0B15)', borderRadius: '13px 13px 0 0' }} />
                      <div style={{ padding: '10px 10px' }}>
                        <div style={{ fontSize: 13, fontWeight: 600, color: '#F5F5FA' }}>{tx.themeDark}</div>
                        <div style={{ fontSize: 11, color: '#86869A', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{tx.themeDarkSub}</div>
                      </div>
                    </div>
                  </div>
                </div>
                {/* Design style — explicit personality pick. "Auto" lets the
                    design system choose; Doodle is the fun hand-drawn look. */}
                <div className="cr-card cr-card-hairline" style={{ padding: 18, minWidth: 0, gridColumn: '1 / -1' }}>
                  <div className="eyebrow" style={{ marginBottom: 12 }}>{tx.designStyle}</div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {([
                      { key: null, label: tx.styleAuto, hint: tx.styleAutoSub },
                      { key: 'studio', label: tx.styleStudio, hint: tx.styleStudioSub },
                      { key: 'doodle', label: tx.styleDoodle, hint: tx.styleDoodleSub },
                      { key: 'elegant', label: tx.styleLuxury, hint: tx.styleLuxurySub },
                      { key: 'minimal', label: tx.styleMinimal, hint: tx.styleMinimalSub },
                      { key: 'playful', label: tx.stylePlayful, hint: tx.stylePlayfulSub },
                      { key: 'bold', label: tx.styleBold, hint: tx.styleBoldSub },
                      { key: 'classic', label: tx.styleClassic, hint: tx.styleClassicSub },
                    ] as { key: string | null; label: string; hint: string }[]).map((opt) => (
                      <div
                        key={opt.key ?? 'auto'}
                        className={'opt ' + (designStyle === opt.key ? 'selected' : '')}
                        onClick={() => setDesignStyle(opt.key)}
                        style={{ flex: '1 1 120px', padding: '12px 10px', minWidth: 0, cursor: 'pointer' }}
                      >
                        <div style={{ fontSize: 13, fontWeight: 600, color: '#F5F5FA', lineHeight: 1.2 }}>{opt.label}</div>
                        <div style={{ fontSize: 11, color: '#86869A', marginTop: 3, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{opt.hint}</div>
                      </div>
                    ))}
                  </div>
                </div>
                {/* Senior Designer mode — the merchant briefs the AI designer
                    in their own words, and chooses how much freedom it gets. */}
                <div className="cr-card cr-card-hairline" style={{ padding: 18, minWidth: 0, gridColumn: '1 / -1' }} data-testid="design-brief-card">
                  <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', marginBottom: 12 }}>
                    <div>
                      <div className="eyebrow" style={{ marginBottom: 4 }}>{tx.briefTitle}</div>
                      <div style={{ fontSize: 12, color: '#86869A', lineHeight: 1.5, maxWidth: 520 }}>
                        {tx.briefBody}
                      </div>
                    </div>
                    <div className="cr-freedom" style={{ display: 'flex', gap: 6, flexShrink: 0 }} role="radiogroup" aria-label={tx.briefFreedomLabel}>
                      {FREEDOM_OPTIONS.map((opt) => (
                        <div
                          key={opt.key}
                          role="radio"
                          aria-checked={designFreedom === opt.key}
                          tabIndex={0}
                          className={'opt ' + (designFreedom === opt.key ? 'selected' : '')}
                          onClick={() => setDesignFreedom(opt.key)}
                          onKeyDown={(e) => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); setDesignFreedom(opt.key) } }}
                          style={{ padding: '10px 12px', minWidth: 0, cursor: 'pointer' }}
                        >
                          <div style={{ fontSize: 13, fontWeight: 600, color: '#F5F5FA', lineHeight: 1.2 }}>{tx.freedom[opt.key].label}</div>
                          <div className="cr-freedom-hint" style={{ fontSize: 11, color: '#86869A', marginTop: 3, whiteSpace: 'nowrap' }}>{tx.freedom[opt.key].hint}</div>
                        </div>
                      ))}
                    </div>
                  </div>
                  <div style={{ position: 'relative', background: 'rgba(255,255,255,.03)', border: '1px solid rgba(255,255,255,.08)', borderRadius: 12, overflow: 'hidden' }}>
                    <textarea
                      value={designBrief}
                      data-testid="design-brief"
                      aria-label={tx.briefInputLabel}
                      onChange={(e) => setDesignBrief(e.target.value.slice(0, DESIGN_BRIEF_MAX))}
                      placeholder={tx.briefPlaceholder}
                      rows={4}
                      style={{
                        width: '100%',
                        background: 'transparent',
                        border: 'none',
                        fontSize: 14,
                        padding: '14px 16px 36px',
                        outline: 'none',
                        resize: 'vertical',
                        color: '#F5F5FA',
                        lineHeight: 1.55,
                        fontFamily: "'Geist', 'Inter', -apple-system, sans-serif",
                        boxShadow: 'none',
                      }}
                    />
                    <div className="num" style={{ position: 'absolute', right: 12, bottom: 10, fontSize: 11, color: designBrief.length > DESIGN_BRIEF_MAX - 100 ? '#FFB020' : '#5A5A6E' }}>
                      {designBrief.length} / {DESIGN_BRIEF_MAX}
                    </div>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 10 }}>
                    <span className="eyebrow" style={{ marginRight: 4 }}>{tx.exampleColon}</span>
                    {BRIEF_EXAMPLES[language === 'ms' ? 'ms' : 'en'].map((ex) => (
                      <button
                        key={ex.id}
                        type="button"
                        data-testid={`brief-example-${ex.id}`}
                        onClick={() => setDesignBrief(appendBriefExample(designBrief, ex.text))}
                        style={{ fontSize: 11, padding: '5px 10px', borderRadius: 999, background: 'rgba(255,255,255,.04)', border: '1px solid rgba(255,255,255,.1)', color: '#B8B8C8', cursor: 'pointer' }}
                      >
                        {ex.label}
                      </button>
                    ))}
                  </div>
                  {designFreedom === 'guided' && (
                    <div style={{ fontSize: 11, color: '#86869A', marginTop: 10, lineHeight: 1.5 }}>
                      {tx.briefGuidedNote}
                    </div>
                  )}
                </div>
              </div>
            </section>

            {/* ── 07 Hero image ── */}
            <section id="cr-step-hero" className="cr-sec" style={{ marginBottom: 32 }}>
              <div style={{ marginBottom: 20 }}>
                <div className="section-num" style={{ marginBottom: 10 }}>
                  <span className="dot" />{tx.secHeroEyebrow}{' '}<span className="cr-optional">{tx.optionalPill}</span>
                </div>
                <h2 style={{ fontSize: 28, fontWeight: 700, letterSpacing: '-0.025em', margin: 0, color: '#F5F5FA', lineHeight: 1.1 }}>{tx.secHeroTitle}</h2>
                <p style={{ color: '#86869A', fontSize: 14, margin: '8px 0 0', maxWidth: 540, lineHeight: 1.5 }}>{tx.secHeroBody}</p>
              </div>
              <div className="cr-card cr-card-hairline" style={{ padding: 12, marginBottom: 12, display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
                <div
                  onClick={() => document.getElementById('v3-logo-upload')?.click()}
                  title={tx.shopLogo}
                  style={{ width: 56, height: 56, borderRadius: 12, border: logoUrl ? '1px solid rgba(255,255,255,.12)' : '1.5px dashed rgba(255,255,255,.14)', background: logoUrl ? '#fff' : 'rgba(255,255,255,.02)', display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', overflow: 'hidden', flexShrink: 0, position: 'relative' }}
                >
                  {logoUrl ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={logoUrl} alt={tx.logoAlt} style={{ width: '100%', height: '100%', objectFit: 'contain', padding: 4 }} />
                  ) : (
                    <Upload size={16} color="#86869A" />
                  )}
                  {uploadingLogo && (
                    <div style={{ position: 'absolute', inset: 0, background: 'rgba(5,5,12,.5)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                      <div style={{ width: 14, height: 14, border: '1.5px solid rgba(255,255,255,.25)', borderTopColor: '#C7FF3D', borderRadius: '50%', animation: 'spin .8s linear infinite' }} />
                    </div>
                  )}
                  <input id="v3-logo-upload" type="file" accept="image/png,image/jpeg,image/jpg,image/webp" onClick={guardUploadClick} onChange={(e) => { const f = e.target.files?.[0]; if (f) handleLogoFile(f); e.target.value = '' }} style={{ position: 'absolute', opacity: 0, width: 0, height: 0 }} />
                </div>
                <div style={{ flex: 1, minWidth: 160 }}>
                  <div style={{ fontSize: 13, fontWeight: 500, color: '#F5F5FA' }}>{tx.shopLogo}{' '}<span style={{ color: '#5A5A6E', fontWeight: 400 }}>{tx.optionalParen}</span></div>
                  <div style={{ fontSize: 11, color: '#86869A', marginTop: 2 }}>{tx.logoNote}</div>
                </div>
                {logoUrl && (
                  <button type="button" className="cr-btn cr-btn-ghost" onClick={() => setLogoUrl('')} style={{ height: 32, padding: '0 10px', fontSize: 12 }}>{tx.remove}</button>
                )}
              </div>
              <div className="cr-card cr-card-hairline" style={{ padding: 16, display: 'flex', gap: 14, alignItems: 'stretch', flexWrap: 'wrap' }}>
                <div
                  onDragOver={(e) => { e.preventDefault(); e.currentTarget.style.borderColor = 'rgba(107,92,255,.5)'; e.currentTarget.style.background = 'rgba(79,61,255,.04)'; }}
                  onDragLeave={(e) => { e.currentTarget.style.borderColor = 'rgba(255,255,255,.12)'; e.currentTarget.style.background = 'rgba(255,255,255,.015)'; }}
                  onDrop={(e) => { e.currentTarget.style.borderColor = 'rgba(255,255,255,.12)'; e.currentTarget.style.background = 'rgba(255,255,255,.015)'; handleHeroDrop(e); }}
                  onClick={() => document.getElementById('v3-hero-upload')?.click()}
                  style={{ flex: '1 1 280px', minWidth: 240, minHeight: 160, border: '1.5px dashed rgba(255,255,255,.12)', borderRadius: 14, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 10, cursor: 'pointer', background: 'rgba(255,255,255,.015)', transition: 'all 220ms', position: 'relative', overflow: 'hidden', padding: 16 }}
                >
                  {(uploadedImages.hero || heroPreview) ? (
                    <>
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src={heroPreview || uploadedImages.hero || ''} alt={tx.heroAlt} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }} />
                      {uploadingHero && (
                        <div style={{ position: 'absolute', inset: 0, background: 'rgba(5,5,12,.5)', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8 }}>
                          <div style={{ width: 18, height: 18, border: '2px solid rgba(255,255,255,.25)', borderTopColor: '#C7FF3D', borderRadius: '50%', animation: 'spin .8s linear infinite' }} />
                          <span style={{ fontSize: 12, color: '#F5F5FA' }}>{tx.uploading}</span>
                        </div>
                      )}
                      {uploadedImages.hero && !uploadingHero && (
                        <span className="pill pill-volt" style={{ position: 'absolute', bottom: 8, left: 8, padding: '2px 8px', fontSize: 9 }}>
                          <span className="led" /> {tx.uploaded}
                        </span>
                      )}
                      <button
                        onClick={(e) => { e.stopPropagation(); removeHero(); }}
                        type="button"
                        aria-label={tx.removePhoto}
                        style={{ position: 'absolute', top: 8, right: 8, width: 26, height: 26, borderRadius: '50%', background: 'rgba(5,5,12,.7)', border: '1px solid rgba(255,255,255,.15)', color: '#F5F5FA', cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 12 }}
                      >
                        ✕
                      </button>
                    </>
                  ) : (
                    <>
                      <div style={{ width: 40, height: 40, borderRadius: 11, background: 'rgba(79,61,255,.1)', border: '1px solid rgba(107,92,255,.25)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#BAB0FF' }}>
                        <Upload size={18} />
                      </div>
                      <div style={{ textAlign: 'center' }}>
                        <div style={{ fontSize: 13, color: '#F5F5FA', fontWeight: 500 }}>{tx.dropPhotoOr}{' '}<span style={{ color: '#BAB0FF' }}>{tx.browse}</span></div>
                        <div style={{ fontSize: 11, color: '#5A5A6E', marginTop: 4 }}>{tx.photoFormats}</div>
                      </div>
                    </>
                  )}
                  <input id="v3-hero-upload" type="file" accept="image/png,image/jpeg,image/jpg,image/webp" onClick={guardUploadClick} onChange={handleHeroInputChange} style={{ position: 'absolute', opacity: 0, width: 0, height: 0 }} />
                </div>
                <div style={{ flex: '1 1 200px', minWidth: 180, display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <button
                    type="button"
                    onClick={() => setImageChoice('ai')}
                    className="cr-btn cr-btn-ghost"
                    style={{ justifyContent: 'flex-start', height: 52, gap: 10, padding: '0 12px', textAlign: 'left' }}
                  >
                    <div style={{ width: 30, height: 30, borderRadius: 8, background: 'rgba(199,255,61,.1)', border: '1px solid rgba(199,255,61,.25)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#C7FF3D', flexShrink: 0 }}>
                      <Sparkles size={14} />
                    </div>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: 13, fontWeight: 500 }}>{tx.heroAi}</div>
                      <div style={{ fontSize: 11, color: '#86869A' }}>{tx.heroAiSub}</div>
                    </div>
                  </button>
                </div>
              </div>

              {heroPosterWarning && uploadedImages.hero && (
                <div data-testid="hero-poster-warning" style={{ marginTop: 10, padding: '12px 14px', background: 'rgba(255,176,32,.06)', border: '1px solid rgba(255,176,32,.3)', borderRadius: 12, fontSize: 12, color: '#FFB020', lineHeight: 1.5 }}>
                  <div style={{ marginBottom: 8 }}>{heroPosterWarning === 'text' ? tx.posterTextHeavy : tx.posterPortrait}</div>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button type="button" className="chip" onClick={moveHeroToMenuBoard} style={{ borderColor: 'rgba(255,176,32,.35)', background: 'rgba(255,176,32,.08)', color: '#FFB020' }}>{tx.useAsMenuBoard}</button>
                    <button type="button" className="chip" onClick={() => setHeroPosterWarning(null)} style={{ color: '#B8B8C8' }}>{tx.keepAsHero}</button>
                  </div>
                </div>
              )}

              {/* Hero IMAGE prompt — the merchant's own description of the
                  hero visual. Without an upload it drives the AI-generated
                  hero. WITH an upload nothing is generated (the upload IS
                  the hero — the backend only fills a missing slot), but the
                  description is still what seeds the hero VIDEO's scene, so
                  the clip depicts the merchant's actual place rather than a
                  generic one. This card used to be hidden the moment a photo
                  was uploaded, which is exactly the case where the video had
                  nothing to go on. Deliberately separate from the hero VIDEO
                  prompt below, which describes MOTION only. */}
              <div className="cr-card cr-card-hairline" style={{ padding: 16, marginTop: 14 }} data-testid="hero-image-prompt-card">
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                  <span style={{ fontSize: 14, fontWeight: 600, color: '#F5F5FA' }}>
                    {uploadedImages.hero ? tx.heroPromptLabel : tx.heroPromptTitle}
                  </span>
                  <span style={{ fontSize: 11, color: '#5A5A6E' }}>{tx.optionalParen}</span>
                </div>
                <input
                  type="text"
                  className="cr-input"
                  value={heroImagePrompt}
                  onChange={(e) => setHeroImagePrompt(e.target.value.slice(0, 400))}
                  placeholder={
                    uploadedImages.hero
                      ? tx.heroPromptPhUploaded
                      : tx.heroPromptPhEmpty
                  }
                  aria-label={uploadedImages.hero ? tx.heroPromptAriaUploaded : tx.heroPromptAriaEmpty}
                  maxLength={400}
                />
                <div style={{ fontSize: 11, color: '#5A5A6E', marginTop: 6, lineHeight: 1.5 }}>
                  {uploadedImages.hero
                    ? tx.heroPromptNoteUploaded
                    : tx.heroPromptNoteEmpty}
                </div>
              </div>

              {/* Hero VIDEO background — hidden while HERO_VIDEO_ENABLED is off server-side */}
              {heroVideoOptions && (
                <div className="cr-card cr-card-hairline" style={{ padding: 16, marginTop: 14 }} data-testid="hero-video-card">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                    <div style={{ width: 36, height: 36, borderRadius: 10, background: 'rgba(79,61,255,.1)', border: '1px solid rgba(107,92,255,.25)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 18, flexShrink: 0 }}>🎬</div>
                    <div style={{ flex: '1 1 200px', minWidth: 0 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <span style={{ fontSize: 14, fontWeight: 600, color: '#F5F5FA' }}>{tx.videoTitle}</span>
                        <span className="pill pill-volt" style={{ padding: '2px 8px', fontSize: 9 }}><span className="led" /> {tx.newBadge}</span>
                      </div>
                      <div style={{ fontSize: 12, color: '#86869A', marginTop: 3, lineHeight: 1.45 }}>
                        {tx.videoDescA}{' '}{heroVideoOptions.duration_seconds} {tx.videoDescB}{' '}<strong style={{ color: '#BAB0FF', fontWeight: 600 }}>{tx.publishWord}</strong> {tx.videoDescC}
                        {heroVideoAccess && !heroVideoAccess.free && (
                          <span style={{ display: 'block', marginTop: 4, color: heroVideoAccess.allowed ? '#C7FF3D' : '#FFB86B' }}>
                            RM{heroVideoAccess.price_rm.toFixed(0)} {tx.videoPerClip}{' '}{heroVideoAccess.credits}
                            {!heroVideoAccess.allowed &&
                              (heroVideoAccess.requires_upgrade
                                ? tx.videoNeedUpgrade
                                : tx.videoBuyInEditor)}
                          </span>
                        )}
                      </div>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={heroVideoWanted}
                      aria-label={tx.videoAddLabel}
                      onClick={() => setHeroVideoWantedRemembered(!heroVideoWanted)}
                      style={{ width: 46, height: 26, borderRadius: 13, border: '1px solid rgba(255,255,255,.14)', background: heroVideoWanted ? 'linear-gradient(180deg, #DDFF7A, #C7FF3D)' : 'rgba(255,255,255,.06)', position: 'relative', cursor: 'pointer', flexShrink: 0, transition: 'background 180ms', padding: 0 }}
                    >
                      <span style={{ position: 'absolute', top: 2, left: heroVideoWanted ? 22 : 2, width: 20, height: 20, borderRadius: '50%', background: heroVideoWanted ? '#05050C' : '#F5F5FA', transition: 'left 180ms' }} />
                    </button>
                  </div>

                  {heroVideoWanted && (
                    <div style={{ marginTop: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        {heroVideoOptions.styles.map((preset) => {
                          const active = preset.key === heroVideoStyle
                          return (
                            <button
                              key={preset.key}
                              type="button"
                              onClick={() => setHeroVideoStyleRemembered(preset.key)}
                              aria-pressed={active}
                              className="cr-btn cr-btn-ghost"
                              style={{ height: 34, padding: '0 12px', fontSize: 12, borderColor: active ? 'rgba(199,255,61,.6)' : undefined, background: active ? 'rgba(199,255,61,.1)' : undefined, color: active ? '#C7FF3D' : undefined }}
                            >
                              {preset.label_ms}
                            </button>
                          )
                        })}
                      </div>
                      <input
                        type="text"
                        className="cr-input"
                        value={heroVideoPrompt}
                        onChange={(e) => setHeroVideoPrompt(e.target.value.slice(0, 200))}
                        placeholder={tx.videoScenePlaceholder}
                        aria-label={tx.videoSceneLabel}
                        maxLength={200}
                      />
                      <div style={{ fontSize: 11, color: '#5A5A6E' }}>
                        {tx.videoMotionA}{' '}<strong style={{ color: '#BAB0FF', fontWeight: 600 }}>{tx.videoMotionB}</strong> {tx.videoMotionC}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>

            {/* The same button again, for a merchant who has scrolled all the way down here. */}
            {error && !loading && (
              <div className="banner-accent" style={{ background: 'linear-gradient(90deg, rgba(239,68,68,.06), transparent)', border: '1px solid rgba(239,68,68,.22)' }}>
                <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#EF4444' }} />
                <span style={{ fontSize: 13, color: '#FCA5A5' }}>{error}</span>
              </div>
            )}
            <button type="button" onClick={handleGenerate} disabled={loading} className="cr-gen-btn" data-testid="generate-button-advanced" style={{ marginTop: 16, minHeight: 56, fontSize: 17 }}>
              <Sparkles size={18} /> {loading ? tx.generating : tx.generate}
            </button>
            </div>
            )}

            {loading && (
              <div style={{ position: 'fixed', inset: 0, zIndex: 100, background: 'rgba(5,5,12,.92)', backdropFilter: 'blur(24px)', WebkitBackdropFilter: 'blur(24px)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16, overflowY: 'auto' }}>
                {/* Background dotgrid + radial pulse */}
                <div className="dotgrid" style={{ position: 'absolute', inset: 0, opacity: .5, maskImage: 'radial-gradient(ellipse at center, black 20%, transparent 70%)', WebkitMaskImage: 'radial-gradient(ellipse at center, black 20%, transparent 70%)', pointerEvents: 'none' }} />
                <div className="ai-pulse" style={{ position: 'absolute', top: '40%', left: '50%', width: 600, height: 600, marginLeft: -300, marginTop: -300, borderRadius: '50%', background: 'radial-gradient(circle, rgba(79,61,255,.3), transparent 60%)', pointerEvents: 'none' }} />

                {error ? (
                  <div className="cr-card cr-card-hairline" style={{ padding: 40, maxWidth: 560, width: '100%', position: 'relative', zIndex: 1 }}>
                    <div style={{ textAlign: 'center' }}>
                      <div style={{ width: 64, height: 64, borderRadius: '50%', background: 'rgba(239,68,68,.1)', border: '1px solid rgba(239,68,68,.25)', display: 'flex', alignItems: 'center', justifyContent: 'center', margin: '0 auto 20px', fontSize: 28 }}>❌</div>
                      <h3 style={{ fontSize: 22, fontWeight: 700, color: '#F5F5FA', margin: '0 0 8px' }}>{tx.buildFailedTitle}</h3>
                      <p style={{ fontSize: 14, color: '#86869A', margin: '0 0 20px' }}>{tx.buildFailedBody}</p>
                      <div style={{ padding: 14, background: 'rgba(239,68,68,.06)', border: '1px solid rgba(239,68,68,.2)', borderRadius: 12, marginBottom: 24, textAlign: 'left' }}>
                        <p style={{ fontSize: 13, color: '#FCA5A5', margin: 0 }}>{error}</p>
                      </div>
                      <div style={{ display: 'flex', gap: 10, justifyContent: 'center' }}>
                        <button onClick={() => { clearPendingGeneration(); setLoading(false); setError(''); setProgress(0); }} className="cr-btn-ghost cr-btn">{tx.buildCancel}</button>
                        <button onClick={() => { setError(''); setProgress(0); handleGenerate(); }} className="cr-btn" style={{ background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff', boxShadow: '0 0 0 1px rgba(107,92,255,.5), 0 8px 24px rgba(79,61,255,.35)' }}>{tx.buildRetry}</button>
                      </div>
                    </div>
                  </div>
                ) : earlyPreview ? (
                  <EarlyPreview
                    html={earlyPreview.html}
                    imagesPending={earlyPreview.imagesPending}
                    progress={progress}
                    language={language}
                  />
                ) : (
                  <BuildProgress
                    tx={tx}
                    progress={progress}
                    kind={buildKind}
                    startedAt={buildStartedAt}
                    businessName={businessName}
                    jobId={currentJobId}
                    staleWarning={staleWarning}
                  />
                )}
              </div>
            )}
          </div>
        ) : styleVariations.length > 0 && !selectedStyle ? (
          <div style={{ maxWidth: 1200, margin: '0 auto' }}>
            {/* Success banner */}
            <div className="banner-accent float-in" style={{ background: 'linear-gradient(90deg, rgba(199,255,61,.06), transparent)', border: '1px solid rgba(199,255,61,.22)' }}>
              <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#C7FF3D' }} />
              <div style={{ width: 36, height: 36, borderRadius: 10, background: 'rgba(199,255,61,.1)', border: '1px solid rgba(199,255,61,.3)', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
                <Check size={16} style={{ color: '#C7FF3D' }} />
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA' }}>{tx.variationsReady(styleVariations.length)}</div>
                <div style={{ fontSize: 12, color: '#86869A', marginTop: 2 }}>
                  {tx.templateLabel}{' '}<span style={{ fontWeight: 600 }}>{templateUsed}</span> {tx.featuresLabel}{' '}<span style={{ fontWeight: 600 }}>{detectedFeatures.join(', ')}</span>
                </div>
                <div style={{ fontSize: 12, color: '#86869A', marginTop: 4 }}>{tx.variationsHint}</div>
              </div>
            </div>

            <button
              onClick={() => { clearPendingGeneration(); setStyleVariations([]); setGeneratedHtml(''); setError(''); setPublishedUrl(''); rememberPreparedHeroVideoJob(null); setHeroVideoJob(null); }}
              className="cr-btn cr-btn-ghost"
              style={{ marginBottom: 24 }}
            >
              {tx.createAnother}
            </button>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 20, marginBottom: 32 }}>
              {styleVariations.map((variation, idx) => {
                const styleInfo: Record<string, { name: string; icon: string; gradient: string; description: string }> = {
                  modern: { name: tx.styleModern, icon: '🎨', gradient: 'linear-gradient(135deg, #6B5CFF, #4F3DFF)', description: tx.styleModernDesc },
                  minimal: { name: tx.styleMinimal, icon: '✨', gradient: 'linear-gradient(135deg, #5A5A6E, #3A3A4A)', description: tx.styleMinimalDesc },
                  bold: { name: tx.styleBold, icon: '⚡', gradient: 'linear-gradient(135deg, #F97316, #EF4444)', description: tx.styleBoldDesc },
                };
                const info = styleInfo[variation.style] || {
                  name: variation.name || variation.style,
                  icon: '🎯',
                  gradient: 'linear-gradient(135deg, #6B5CFF, #4F3DFF)',
                  description: variation.description || tx.styleCustom,
                };

                return (
                  <div
                    key={idx}
                    className="cr-var-card"
                    onClick={() => { console.log('Selecting variation:', variation); handleSelectVariation(variation); }}
                  >
                    {/* Style header bar */}
                    <div style={{ padding: '16px 20px', background: info.gradient, borderRadius: '20px 20px 0 0' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                        <span style={{ fontSize: 20 }}>{info.icon}</span>
                        <span style={{ fontSize: 16, fontWeight: 700, color: '#fff' }}>{info.name}</span>
                      </div>
                      <p style={{ fontSize: 12, color: 'rgba(255,255,255,.75)', margin: 0 }}>{info.description}</p>
                    </div>

                    {/* Preview iframe */}
                    <div style={{ position: 'relative', height: 380, background: '#0A0A14' }}>
                      {variation.html ? (
                        <iframe
                          srcDoc={variation.html}
                          style={{ width: '100%', height: '100%', border: 0, pointerEvents: 'none' }}
                          title={`${tx.previewTitle} — ${info.name}`}
                          sandbox="allow-same-origin"
                        />
                      ) : (
                        <div style={{ width: '100%', height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#5A5A6E', fontSize: 13 }}>
                          {tx.noPreview}
                        </div>
                      )}
                      {/* Hover overlay */}
                      <div className="cr-var-overlay">
                        <span className="cr-btn" style={{ background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff', boxShadow: '0 8px 24px rgba(79,61,255,.4)' }}>
                          <Eye size={16} /> {tx.viewFullDesign}
                        </span>
                      </div>
                    </div>

                    {/* Footer */}
                    <div style={{ padding: '12px 20px', borderTop: '1px solid rgba(255,255,255,.04)', textAlign: 'center' }}>
                      <span style={{ fontSize: 12, color: '#5A5A6E' }}>
                        {variation.html ? tx.tapToView(Math.round(variation.html.length / 1024)) : tx.noContent}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ) : (
          <div style={{ maxWidth: 1200, margin: '0 auto' }}>
            {/* Success banner */}
            <div className="banner-accent float-in" style={{ background: 'linear-gradient(90deg, rgba(199,255,61,.06), transparent)', border: '1px solid rgba(199,255,61,.22)' }}>
              <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#C7FF3D' }} />
              <div style={{ width: 36, height: 36, borderRadius: 10, background: 'rgba(199,255,61,.1)', border: '1px solid rgba(199,255,61,.3)', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
                <Check size={16} style={{ color: '#C7FF3D' }} />
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 14, fontWeight: 500, color: '#F5F5FA' }}>{tx.siteReadyTitle}</div>
                <div style={{ fontSize: 12, color: '#86869A', marginTop: 2 }}>
                  {tx.templateLabel}{' '}<span style={{ fontWeight: 600 }}>{templateUsed}</span> {tx.featuresLabel}{' '}<span style={{ fontWeight: 600 }}>{detectedFeatures.join(', ')}</span>
                  {selectedStyle && <> {tx.styleLabel}{' '}<span style={{ fontWeight: 600, textTransform: 'capitalize' }}>{selectedStyle}</span></>}
                </div>
                {heroVideoJob && !publishedUrl && (
                  <div data-testid="hero-video-prepared" style={{ fontSize: 12, marginTop: 6, color: heroVideoJob.status === 'ready' ? '#C7FF3D' : '#BAB0FF' }}>
                    {heroVideoJob.status === 'ready'
                      ? tx.videoReadyForPublish
                      : tx.videoWithBuild(heroVideoJob.elapsed_seconds)}
                  </div>
                )}
              </div>
            </div>

            {/* Published URL bar */}
            {publishedUrl && (
              <div className="cr-card cr-card-hairline float-in" style={{ padding: '20px 24px', marginBottom: 20 }}>
                <div style={{ fontSize: 14, fontWeight: 600, color: '#C7FF3D', marginBottom: 8 }}>{tx.publishedTitle}</div>
                <div style={{ fontSize: 13, color: '#86869A', marginBottom: 12 }}>{tx.publishedLiveAt}</div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <input type="text" value={publishedUrl} readOnly className="cr-input" style={{ flex: 1 }} />
                  <a href={publishedUrl} target="_blank" rel="noopener noreferrer" className="cr-btn" style={{ background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff', textDecoration: 'none', boxShadow: '0 0 0 1px rgba(107,92,255,.5), 0 8px 24px rgba(79,61,255,.35)' }}>
                    <Eye size={14} /> {tx.viewLive}
                  </a>
                </div>
                {heroVideoOptions && !heroVideoJob && !heroVideoError && (!heroVideoWanted || (heroVideoAccess && !heroVideoAccess.allowed)) && (
                  <div data-testid="hero-video-nudge" style={{ marginTop: 14, paddingTop: 12, borderTop: '1px solid rgba(255,255,255,.08)', fontSize: 13, color: '#86869A', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <span>
                      {heroVideoWanted
                        ? tx.videoNeedsCreditRm(heroVideoAccess?.price_rm?.toFixed(0) ?? '5')
                        : tx.videoNone}
                    </span>
                    {heroVideoWebsiteId.current ? (
                      <a href={`/editor/${heroVideoWebsiteId.current}`} style={{ color: '#BAB0FF', fontWeight: 600, textDecoration: 'none' }}>
                        {heroVideoWanted ? tx.videoBuyEditor : tx.videoAddEditor}
                      </a>
                    ) : null}
                  </div>
                )}
                {(heroVideoJob || heroVideoError) && (
                  <div data-testid="hero-video-status" style={{ marginTop: 14, paddingTop: 12, borderTop: '1px solid rgba(255,255,255,.08)', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 13 }}>
                    {heroVideoError ? (
                      <>
                        <span style={{ color: '#FF7A7A' }}>🎬 {heroVideoError}</span>
                        <button type="button" onClick={retryHeroVideo} className="cr-btn cr-btn-ghost" style={{ height: 30, padding: '0 10px', fontSize: 12 }}>{tx.retryLower}</button>
                      </>
                    ) : isHeroVideoJobActive(heroVideoJob) ? (
                      <>
                        <div style={{ width: 14, height: 14, border: '2px solid rgba(255,255,255,.25)', borderTopColor: '#C7FF3D', borderRadius: '50%', animation: 'spin .8s linear infinite', flexShrink: 0 }} />
                        <span style={{ color: '#F5F5FA' }}>
                          {heroVideoJob?.status === 'storing' ? tx.videoStoring : tx.videoMaking}
                        </span>
                        <span style={{ color: '#86869A', fontSize: 12 }}>
                          {heroVideoJob?.elapsed_seconds ? `${heroVideoJob.elapsed_seconds}s · ` : ''}{tx.videoUsually}
                        </span>
                      </>
                    ) : heroVideoJob?.status === 'completed' ? (
                      <span style={{ color: '#C7FF3D' }}>
                        {tx.videoInstalledTick}{heroVideoJob.live_site_updated ? tx.videoLiveUpdated : tx.videoLiveSoon}
                      </span>
                    ) : null}
                  </div>
                )}
              </div>
            )}

            {/* Action buttons */}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 24 }}>
              {selectedStyle && styleVariations.length > 0 && (
                <button onClick={handleBackToVariations} className="cr-btn cr-btn-ghost">{tx.backToDesigns}</button>
              )}
              <button onClick={() => setPreviewMode(previewMode === 'single' ? 'multi' : 'single')} className="cr-btn cr-btn-ghost" title={previewMode === 'single' ? tx.viewAllDevices : tx.viewOneDevice}>
                <Layout size={14} /> {previewMode === 'single' ? tx.multiDevice : tx.singleDevice}
              </button>
              <button onClick={handleDownload} className="cr-btn cr-btn-ghost"><Download size={14} /> {tx.downloadHtml}</button>
              <button onClick={handleCopyHtml} className="cr-btn cr-btn-ghost">
                {copied ? <><Check size={14} /> {tx.copied}</> : <><Copy size={14} /> {tx.copyHtml}</>}
              </button>
              <button onClick={() => { if (!projectName.trim()) setProjectName(businessName.trim()); setPreviewSeen(false); setShowPublishModal(true) }} className="cr-btn" style={{ background: 'linear-gradient(180deg, #DDFF7A, #C7FF3D)', color: '#05050C', boxShadow: '0 0 0 1px rgba(199,255,61,.5), 0 8px 24px rgba(199,255,61,.25)' }}>
                <Upload size={14} /> {tx.publishWebsite}
              </button>

              {/* Share dropdown — click-toggled (touch) + hover (pointer devices) */}
              <div ref={shareMenuRef} style={{ position: 'relative' }} className={`group cr-share-group${shareMenuOpen ? ' open' : ''}`}>
                <div style={{ display: 'flex' }}>
                  <button onClick={handleShare} className="cr-btn cr-btn-ghost" style={{ borderTopRightRadius: 0, borderBottomRightRadius: 0 }}><Share2 size={14} /> {tx.share}</button>
                  <button
                    onClick={() => setShareMenuOpen((v) => !v)}
                    className="cr-btn cr-btn-ghost"
                    style={{ borderTopLeftRadius: 0, borderBottomLeftRadius: 0, paddingLeft: 8, paddingRight: 8, marginLeft: -1 }}
                    aria-haspopup="menu"
                    aria-expanded={shareMenuOpen}
                    aria-label={tx.openShareMenu}
                  >
                    <ChevronDown size={14} style={{ transform: shareMenuOpen ? 'rotate(180deg)' : undefined, transition: 'transform 180ms' }} />
                  </button>
                </div>
                <div className="cr-share-menu" role="menu">
                  <button role="menuitem" onClick={() => { setShareMenuOpen(false); handleShareSocial('whatsapp') }} className="cr-share-item"><span style={{ fontSize: 16 }}>💬</span> WhatsApp</button>
                  <button role="menuitem" onClick={() => { setShareMenuOpen(false); handleShareSocial('facebook') }} className="cr-share-item"><span style={{ fontSize: 16 }}>📘</span> Facebook</button>
                  <button role="menuitem" onClick={() => { setShareMenuOpen(false); handleShareSocial('twitter') }} className="cr-share-item"><span style={{ fontSize: 16 }}>🐦</span> Twitter</button>
                  <button role="menuitem" onClick={() => { setShareMenuOpen(false); handleShareSocial('linkedin') }} className="cr-share-item"><span style={{ fontSize: 16 }}>💼</span> LinkedIn</button>
                </div>
              </div>

              <button onClick={() => { clearPendingGeneration(); setGeneratedHtml(''); setStyleVariations([]); setSelectedStyle(null); setError(''); setPublishedUrl(''); setHeroVideoJob(null); setHeroVideoError(null); rememberPreparedHeroVideoJob(null); resetMerchantInputs() }} className="cr-btn cr-btn-ghost">{tx.createAnother}</button>
            </div>

            {previewMode === 'single' ? (
              <DevicePreview
                htmlContent={generatedHtml}
                title={selectedStyle ? tx.previewStyleTitle(selectedStyle.toUpperCase()) : tx.previewTitle}
                labels={deviceLabels}
              />
            ) : (
              <MultiDevicePreview
                htmlContent={generatedHtml}
                title={selectedStyle ? tx.multiPreviewStyleTitle(selectedStyle.toUpperCase()) : tx.multiPreviewTitle}
                labels={deviceLabels}
              />
            )}
          </div>
        )}
      </main>

      {showPublishModal && (() => {
        // Derive 5-state machine from existing primitives (no new backend).
        type PubState = 'preview' | 'edit' | 'available' | 'taken' | 'publishing' | 'success'
        const pubState: PubState =
          publishedUrl ? 'success'
          : publishing ? 'publishing'
          : !previewSeen ? 'preview'
          : (subdomain && subdomainError) ? 'taken'
          : (subdomain && !subdomainError && pubChecked) ? 'available'
          : 'edit'

        const stateMeta: Record<PubState, { l: string; desc: string }> = {
          preview:     { l: tx.pubPreviewTitle, desc: tx.pubPreviewSub },
          edit:        { l: tx.pubEditTitle,  desc: tx.pubEditSub },
          available:   { l: tx.pubAvailableTitle,    desc: tx.pubAvailableSub },
          taken:       { l: tx.pubTakenTitle,          desc: tx.pubTakenSub },
          publishing:  { l: tx.pubPublishingTitle,   desc: tx.pubPublishingSub },
          success:     { l: tx.pubLiveTitle,                  desc: tx.pubLiveSub },
        }
        const meta = stateMeta[pubState]

        // Suggest 3 alternatives when 'taken' (client-side suffix patterns)
        const suggestions = (() => {
          const base = subdomain.replace(/[^a-z0-9]/g, '') || 'kedai'
          return [`${base}-sa`, `${base}-mamak`, `${base}98`]
            .map(s => s.slice(0, 30))
            .filter(s => !validateSubdomain(s, tx))
        })()

        const closeModal = () => {
          setShowPublishModal(false)
          setError('')
          setSubdomainError(null)
          setSubdomainConflict(null)
          setPubChecked(false)
          setPreviewSeen(false)
        }

        // Format first, then the live check: a slug another merchant owns is
        // "taken" here, not a 409 after the merchant pressed publish.
        const handleCheckAvailability = async () => {
          const v = validateSubdomain(subdomain, tx)
          if (v) { setSubdomainError(v); setPubChecked(true); return }
          setCheckingSubdomain(true)
          try {
            const res = await fetch(`${API_BASE_URL}/api/subdomain/check/${encodeURIComponent(subdomain)}`)
            const data = await res.json().catch(() => ({}))
            if (res.ok && data && data.available === false && !data.error) {
              setSubdomainError(tx.pubTakenSub)
            } else {
              setSubdomainError(null)
            }
          } catch {
            setSubdomainError(null) // offline: the publish call still refuses a taken slug
          } finally {
            setCheckingSubdomain(false)
            setPubChecked(true)
          }
        }

        const copyLiveUrl = () => {
          navigator.clipboard.writeText(publishedUrl).then(
            () => { setCopied(true); setTimeout(() => setCopied(false), 1800); toast.success(tx.urlCopied) },
            () => toast.error(tx.copyFailed)
          )
        }

        return (
          <div style={{ position: 'fixed', inset: 0, background: 'rgba(5,5,12,.7)', backdropFilter: 'blur(16px)', WebkitBackdropFilter: 'blur(16px)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 110, padding: 24 }} onClick={closeModal}>
            <div className="float-in" onClick={(e) => e.stopPropagation()} style={{ width: 520, maxWidth: '100%', maxHeight: '90vh', overflow: 'auto', background: '#0F0F1A', border: '1px solid rgba(255,255,255,.08)', borderRadius: 22, boxShadow: '0 40px 100px rgba(0,0,0,.6), 0 0 0 1px rgba(107,92,255,.15), 0 0 80px rgba(79,61,255,.15)', position: 'relative' }}>
              <div style={{ padding: 28, position: 'relative' }}>
                <button onClick={closeModal} className="cr-btn-icon" aria-label={tx.close} style={{ position: 'absolute', top: 16, right: 16, width: 32, height: 32 }}>
                  <XIcon size={14} />
                </button>

                {/* Header with state-aware icon */}
                <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 6 }}>
                  {pubState === 'success' ? (
                    <div style={{ width: 44, height: 44, borderRadius: 12, background: 'linear-gradient(135deg, #C7FF3D, #22C08F)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 0 30px rgba(199,255,61,.5)', color: '#05050C' }}>
                      <Check size={22} strokeWidth={3} />
                    </div>
                  ) : pubState === 'taken' ? (
                    <div style={{ width: 44, height: 44, borderRadius: 12, background: 'rgba(255,90,95,.1)', border: '1px solid rgba(255,90,95,.3)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#FF8A8E' }}>
                      <XIcon size={20} />
                    </div>
                  ) : pubState === 'publishing' ? (
                    <div style={{ width: 44, height: 44, borderRadius: 12, background: 'rgba(79,61,255,.15)', border: '1px solid rgba(107,92,255,.4)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                      <div style={{ width: 18, height: 18, borderRadius: '50%', border: '2px solid rgba(255,255,255,.15)', borderTopColor: '#C7FF3D', animation: 'orbit 800ms linear infinite' }} />
                    </div>
                  ) : (
                    <div style={{ width: 44, height: 44, borderRadius: 12, background: 'linear-gradient(135deg, #6B5CFF, #4F3DFF)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 0 30px rgba(79,61,255,.4)', color: '#fff' }}>
                      <Globe size={20} />
                    </div>
                  )}
                  <div>
                    <div className="eyebrow" style={{ color: pubState === 'success' ? '#C7FF3D' : pubState === 'taken' ? '#FF8A8E' : '#BAB0FF', marginBottom: 4 }}>{tx.pubEyebrow}</div>
                    <h3 style={{ fontSize: 22, fontWeight: 700, letterSpacing: '-0.025em', margin: 0, color: '#F5F5FA' }}>{meta.l}</h3>
                  </div>
                </div>
                <p style={{ color: '#86869A', fontSize: 14, lineHeight: 1.5, margin: '12px 0 22px' }}>{meta.desc}</p>

                {/* Preview before publish: the gate's mobile screenshot (or
                    the page itself at phone width when no screenshot exists) */}
                {pubState === 'preview' && (
                  <div data-testid="publish-preview-step">
                    <div style={{ borderRadius: 14, border: '1px solid rgba(255,255,255,.08)', background: '#16161F', overflow: 'auto', maxHeight: 420, display: 'flex', justifyContent: 'center', alignItems: 'flex-start' }}>
                      {gatePreview?.url ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={gatePreview.url} alt={tx.pubPreviewAlt} style={{ width: 300, maxWidth: '100%', height: 'auto', display: 'block', flexShrink: 0 }} />
                      ) : (
                        <iframe title={tx.pubPreviewFrame} srcDoc={generatedHtml} sandbox="allow-same-origin" style={{ width: 390, height: 700, border: 0, background: '#fff', transform: 'scale(.77)', transformOrigin: 'top center', pointerEvents: 'none' }} />
                      )}
                    </div>
                    <div data-testid="publish-preview-gate" style={{ marginTop: 10, padding: '10px 12px', borderRadius: 10, fontSize: 12, lineHeight: 1.5, background: gatePreview?.passed === false ? 'rgba(255,90,95,.06)' : 'rgba(199,255,61,.05)', border: `1px solid ${gatePreview?.passed === false ? 'rgba(255,90,95,.25)' : 'rgba(199,255,61,.2)'}`, color: gatePreview?.passed === false ? '#FF8A8E' : '#DDFF7A' }}>
                      {gatePreviewLine(gatePreview)}
                    </div>
                  </div>
                )}

                {/* Project name + subdomain input — visible in edit/available/taken */}
                {pubState !== 'success' && pubState !== 'publishing' && pubState !== 'preview' && (
                  <>
                    <div style={{ marginBottom: 14 }}>
                      <label className="eyebrow" style={{ display: 'block', color: '#B8B8C8', letterSpacing: '.1em', fontSize: 11, marginBottom: 8 }}>{tx.projectName}</label>
                      <input
                        type="text"
                        value={projectName}
                        onChange={(e) => setProjectName(e.target.value)}
                        placeholder={tx.projectNamePlaceholder}
                        className="cr-input"
                      />
                    </div>
                    <div>
                      <label className="eyebrow" style={{ display: 'block', color: '#B8B8C8', letterSpacing: '.1em', fontSize: 11, marginBottom: 8 }}>{tx.subdomain}</label>
                      <div style={{ display: 'flex', alignItems: 'stretch', background: '#16161F', border: `1px solid ${pubState === 'taken' ? 'rgba(255,90,95,.5)' : pubState === 'available' ? 'rgba(199,255,61,.4)' : 'rgba(255,255,255,.08)'}`, borderRadius: 12, overflow: 'hidden', boxShadow: pubState === 'taken' ? '0 0 0 4px rgba(255,90,95,.12)' : pubState === 'available' ? '0 0 0 4px rgba(199,255,61,.12)' : 'none', transition: 'all 200ms' }}>
                        <input
                          value={subdomain}
                          onChange={(e) => {
                            const value = e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, '')
                            setSubdomainTouched(true)
                            setSubdomain(value)
                            setSubdomainError(validateSubdomain(value, tx))
                            setPubChecked(false)
                          }}
                          placeholder={tx.subdomainPlaceholder}
                          style={{ flex: 1, background: 'transparent', border: 0, padding: '14px 14px', color: '#F5F5FA', fontFamily: "'Geist Mono', monospace", fontSize: 15, outline: 'none' }}
                        />
                        {HAS_DOMAIN_CHOICE ? (
                          <select
                            aria-label={tx.domain}
                            value={siteDomain}
                            onChange={(e) => setSiteDomain(e.target.value as SiteDomain)}
                            style={{ display: 'flex', alignItems: 'center', padding: '0 12px', border: 0, borderLeft: '1px solid rgba(255,255,255,.04)', background: 'transparent', color: '#B8B8C8', fontFamily: "'Geist Mono', monospace", fontSize: 14, outline: 'none', cursor: 'pointer' }}
                          >
                            {SITE_DOMAINS.map(d => (
                              <option key={d} value={d} style={{ background: '#16161F', color: '#F5F5FA' }}>.{d}</option>
                            ))}
                          </select>
                        ) : (
                          <span style={{ display: 'flex', alignItems: 'center', padding: '0 12px', borderLeft: '1px solid rgba(255,255,255,.04)', color: '#B8B8C8', fontFamily: "'Geist Mono', monospace", fontSize: 14 }}>.{DEFAULT_SITE_DOMAIN}</span>
                        )}
                      </div>
                      {pubState === 'taken' && (
                        <div style={{ marginTop: 10, padding: 12, background: 'rgba(255,90,95,.06)', border: '1px solid rgba(255,90,95,.2)', borderRadius: 10, fontSize: 13, color: '#FF8A8E' }}>
                          <div style={{ marginBottom: 6, fontWeight: 500 }}>{subdomainError || tx.trySuggestions}</div>
                          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                            {suggestions.slice(0, 3).map(s => (
                              <button
                                key={s}
                                type="button"
                                onClick={() => { setSubdomain(s); setSubdomainError(null); setPubChecked(true); }}
                                className="chip"
                                style={{ borderColor: 'rgba(255,90,95,.2)', background: 'rgba(255,90,95,.04)', color: '#FF8A8E', fontFamily: "'Geist Mono', monospace", fontSize: 12 }}
                              >{s}</button>
                            ))}
                          </div>
                        </div>
                      )}
                      {pubState === 'available' && (
                        <div style={{ marginTop: 10, padding: '10px 12px', background: 'rgba(199,255,61,.05)', border: '1px solid rgba(199,255,61,.2)', borderRadius: 10, fontSize: 13, color: '#DDFF7A', display: 'flex', alignItems: 'center', gap: 8 }}>
                          <Check size={14} strokeWidth={2.5} /> {tx.pubAvailableInline}
                        </div>
                      )}
                      {pubState === 'edit' && (
                        <p style={{ fontSize: 12, color: '#5A5A6E', marginTop: 8 }}>
                          {tx.subdomainRules}
                        </p>
                      )}
                      {(() => {
                        // A typed slug one letter off the business name goes
                        // live and stays wrong (ayamgepukpaglima). Soft
                        // warning only — a different slug can be deliberate.
                        const mismatch = (pubState === 'edit' || pubState === 'available') ? slugMismatchWarning(subdomain, businessName) : null
                        return mismatch ? (
                          <div style={{ marginTop: 10, padding: '10px 12px', background: 'rgba(255,176,32,.06)', border: '1px solid rgba(255,176,32,.25)', borderRadius: 10, fontSize: 12, color: '#FFB020', display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                            <span style={{ flex: 1, minWidth: 200 }}>{mismatch.message}</span>
                            <button
                              type="button"
                              className="chip"
                              onClick={() => { setSubdomain(mismatch.suggestion); setSubdomainError(validateSubdomain(mismatch.suggestion, tx)); setPubChecked(false) }}
                              style={{ borderColor: 'rgba(255,176,32,.3)', background: 'rgba(255,176,32,.06)', color: '#FFB020', fontFamily: "'Geist Mono', monospace", fontSize: 12 }}
                            >{tx.use}{' '}{mismatch.suggestion}</button>
                          </div>
                        ) : null
                      })()}
                    </div>
                  </>
                )}

                {/* Publishing — a moving bar, no percentage: the publish is one
                    request and reports no progress, so none is shown. */}
                {pubState === 'publishing' && (
                  <div style={{ padding: '20px 0' }}>
                    <div style={{ fontSize: 13, color: '#86869A', marginBottom: 10 }}>{tx.pubPublishingBar}</div>
                    <div style={{ height: 4, background: 'rgba(255,255,255,.05)', borderRadius: 999, overflow: 'hidden' }}>
                      <div className="shimmer" style={{ height: '100%', width: '100%', background: 'linear-gradient(90deg, #4F3DFF, #C7FF3D)', boxShadow: '0 0 12px #C7FF3D' }} />
                    </div>
                  </div>
                )}

                {/* Success — live URL + share */}
                {pubState === 'success' && (
                  <div>
                    <div style={{ padding: 16, background: 'rgba(199,255,61,.05)', border: '1px solid rgba(199,255,61,.2)', borderRadius: 12, marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                      <div style={{ minWidth: 0 }}>
                        <div className="eyebrow" style={{ color: '#C7FF3D' }}>{tx.yourLiveUrl}</div>
                        <div style={{ fontFamily: "'Geist Mono', monospace", fontSize: 14, color: '#F5F5FA', marginTop: 4, wordBreak: 'break-all' }}>{publishedUrl}</div>
                      </div>
                      <button type="button" className="cr-btn cr-btn-ghost" onClick={copyLiveUrl} style={{ padding: '8px 12px' }}>
                        {copied ? <><Check size={13} /> {tx.copiedShort}</> : <><Copy size={13} /> {tx.copy}</>}
                      </button>
                    </div>
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      <button type="button" className="cr-btn cr-btn-ghost" onClick={() => handleShareSocial('whatsapp')} style={{ flex: '1 1 140px' }}>
                        <Share2 size={14} /> {tx.shareWhatsapp}
                      </button>
                      <button
                        type="button"
                        className="cr-btn cr-btn-ghost"
                        onClick={() => window.open(`https://api.qrserver.com/v1/create-qr-code/?size=200x200&data=${encodeURIComponent(publishedUrl)}`, '_blank', 'width=300,height=300')}
                        style={{ flex: '1 1 140px' }}
                      >
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3M21 14v3M14 21h3M21 17v4"/></svg>
                        {tx.qrCode}
                      </button>
                    </div>
                    {/* Click-to-install PWA — shown only when installable */}
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginTop: 12, padding: '12px 16px', background: 'rgba(255,255,255,.03)', border: '1px solid rgba(255,255,255,.08)', borderRadius: 12 }}>
                      <span style={{ fontSize: 13, color: '#86869A' }}>{tx.installNote}</span>
                      <InstallAppButton appName="BinaApp" />
                    </div>
                  </div>
                )}

                {/* A different live site already answers on this subdomain.
                    Publishing over it is destructive and irreversible, so it
                    is the merchant's call and it is spelled out. */}
                {subdomainConflict && pubState !== 'success' && (
                  <div className="banner-accent" style={{ marginTop: 16, marginBottom: 0, background: 'linear-gradient(90deg, rgba(245,158,11,.08), transparent)', border: '1px solid rgba(245,158,11,.28)' }}>
                    <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#F59E0B' }} />
                    <div style={{ fontSize: 13, color: '#FCD34D', lineHeight: 1.5 }}>
                      <strong>{siteHost(subdomainConflict.subdomain, siteDomain)}</strong> {tx.conflictUsedBy}
                      {' '}<strong>{subdomainConflict.existingName || tx.conflictExisting}</strong>.
                      <div style={{ marginTop: 4, color: '#E5B769' }}>
                        {tx.conflictWarn}
                      </div>
                    </div>
                  </div>
                )}

                {/* Error banner */}
                {error && pubState !== 'success' && (
                  <div className="banner-accent" style={{ marginTop: 16, marginBottom: 0, background: 'linear-gradient(90deg, rgba(239,68,68,.06), transparent)', border: '1px solid rgba(239,68,68,.22)' }}>
                    <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: 3, background: '#EF4444' }} />
                    <span style={{ fontSize: 13, color: '#FCA5A5' }}>{error}</span>
                  </div>
                )}

                {/* Actions row */}
                <div style={{ display: 'flex', gap: 10, marginTop: 22 }}>
                  {pubState === 'preview' && (
                    <>
                      <button type="button" className="cr-btn cr-btn-ghost" onClick={closeModal} style={{ flex: 1 }}>{tx.checkAgain}</button>
                      <button
                        type="button"
                        className="cr-btn"
                        data-testid="publish-preview-continue"
                        onClick={() => setPreviewSeen(true)}
                        style={{ flex: 1, background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff', boxShadow: '0 0 0 1px rgba(107,92,255,.5), 0 8px 24px rgba(79,61,255,.35)' }}
                      >
                        {tx.looksOk}
                      </button>
                    </>
                  )}
                  {pubState === 'edit' && (
                    <>
                      <button type="button" className="cr-btn cr-btn-ghost" onClick={closeModal} style={{ flex: 1 }} disabled={publishing}>{tx.cancel}</button>
                      <button
                        type="button"
                        className="cr-btn"
                        onClick={() => void handleCheckAvailability()}
                        disabled={!subdomain || !projectName || checkingSubdomain}
                        style={{ flex: 1, background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff', boxShadow: '0 0 0 1px rgba(107,92,255,.5), 0 8px 24px rgba(79,61,255,.35)', opacity: !subdomain || !projectName ? .35 : 1, cursor: !subdomain || !projectName ? 'not-allowed' : 'pointer' }}
                      >
                        {checkingSubdomain ? tx.checking : tx.checkAvailability}
                      </button>
                    </>
                  )}
                  {pubState === 'available' && subdomainConflict && (
                    <>
                      <button
                        type="button"
                        className="cr-btn"
                        onClick={() => { setSubdomainConflict(null); setPubChecked(false) }}
                        disabled={publishing}
                        style={{ flex: 1, background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff', boxShadow: '0 0 0 1px rgba(107,92,255,.5), 0 8px 24px rgba(79,61,255,.35)' }}
                      >
                        {tx.chooseOtherSub}
                      </button>
                      <button
                        type="button"
                        className="cr-btn cr-btn-ghost"
                        onClick={() => handlePublish({ replaceExisting: true })}
                        disabled={publishing}
                        style={{ flex: 1, color: '#FCA5A5', borderColor: 'rgba(239,68,68,.35)' }}
                      >
                        {tx.replaceThatSite}
                      </button>
                    </>
                  )}
                  {pubState === 'available' && !subdomainConflict && (
                    <>
                      <button type="button" className="cr-btn cr-btn-ghost" onClick={() => setPubChecked(false)} style={{ flex: 1 }} disabled={publishing}>{tx.edit}</button>
                      <button
                        type="button"
                        className="cr-btn"
                        onClick={() => handlePublish()}
                        disabled={publishing || !subdomain || !projectName || !!subdomainError}
                        style={{ flex: 1, background: 'linear-gradient(180deg, #DDFF7A, #C7FF3D)', color: '#05050C', boxShadow: '0 0 0 1px rgba(199,255,61,.5), 0 8px 24px rgba(199,255,61,.25)' }}
                      >
                        <Globe size={14} /> {tx.publishNow}
                      </button>
                    </>
                  )}
                  {pubState === 'taken' && (
                    <button
                      type="button"
                      className="cr-btn"
                      onClick={() => { setPubChecked(false); }}
                      style={{ flex: 1, background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff', boxShadow: '0 0 0 1px rgba(107,92,255,.5), 0 8px 24px rgba(79,61,255,.35)' }}
                    >
                      {tx.tryAnother}
                    </button>
                  )}
                  {pubState === 'success' && (
                    <>
                      <button type="button" className="cr-btn cr-btn-ghost" onClick={closeModal} style={{ flex: 1 }}>{tx.close}</button>
                      <button
                        type="button"
                        className="cr-btn"
                        onClick={() => router.push('/dashboard')}
                        style={{ flex: 1, background: 'linear-gradient(180deg, #DDFF7A, #C7FF3D)', color: '#05050C', boxShadow: '0 0 0 1px rgba(199,255,61,.5), 0 8px 24px rgba(199,255,61,.25)' }}
                      >
                        {tx.openDashboard}
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12h14m-6-7 7 7-7 7" /></svg>
                      </button>
                    </>
                  )}
                </div>
              </div>
            </div>
          </div>
        )
      })()}

      {/* Upgrade Modal */}
      <UpgradeModal
        show={showUpgradeModal}
        currentTier={currentTier}
        targetTier={targetTier}
        onClose={() => setShowUpgradeModal(false)}
      />

      {/* Addon Purchase Modal */}
      <AddonPurchaseModal
        show={showAddonModal}
        addon={selectedAddon}
        onClose={() => setShowAddonModal(false)}
      />

      {/* Location mismatch: story vs address — blocking until answered */}
      {showLocationModal && locationConflicts.length > 0 && (
        <div role="dialog" aria-modal="true" aria-labelledby="cr-loc-title" style={{ position: 'fixed', inset: 0, zIndex: 1000, background: 'rgba(5,5,12,.72)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16 }}>
          <div className="cr-card" style={{ width: '100%', maxWidth: 520, padding: 24 }}>
            <div id="cr-loc-title" style={{ fontSize: 16, fontWeight: 600, color: '#F5F5FA', marginBottom: 6 }}>{tx.locTitle}</div>
            <div style={{ fontSize: 13, color: '#86869A', marginBottom: 16 }}>
              {tx.locBody}
            </div>
            {locationConflicts.map((c) => (
              <div key={c.kind} style={{ marginBottom: 14 }}>
                <div style={{ fontSize: 13, color: '#D6D6E2', marginBottom: 8 }}>{language === 'en' ? c.question_en : c.question}</div>
                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="cr-btn"
                    style={{ background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff' }}
                    onClick={() => {
                      const next = { ...locationResolution, [c.kind]: 'story' as const }
                      setLocationResolution(next)
                      setShowLocationModal(false)
                      void handleGenerate({ skipListening: false, locationResolution: next })
                    }}
                  >
                    {c.story} {tx.locFromStory}
                  </button>
                  <button
                    type="button"
                    className="cr-btn cr-btn-ghost"
                    onClick={() => {
                      const next = { ...locationResolution, [c.kind]: 'address' as const }
                      setLocationResolution(next)
                      setShowLocationModal(false)
                      void handleGenerate({ skipListening: false, locationResolution: next })
                    }}
                  >
                    {c.address} {tx.locFromAddress}
                  </button>
                </div>
              </div>
            ))}
            <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
              <button type="button" className="cr-btn cr-btn-ghost" onClick={() => setShowLocationModal(false)}>{tx.locCancel}</button>
            </div>
          </div>
        </div>
      )}

      {/* AI listening: follow-up questions before planning a thin brief */}
      {showListening && (
        <div role="dialog" aria-modal="true" aria-labelledby="cr-listen-title" style={{ position: 'fixed', inset: 0, zIndex: 1000, background: 'rgba(5,5,12,.72)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16 }}>
          <div className="cr-card" style={{ width: '100%', maxWidth: 560, padding: 24 }}>
            <div id="cr-listen-title" style={{ fontSize: 16, fontWeight: 600, color: '#F5F5FA', marginBottom: 6 }}>{tx.listenTitle}</div>
            <div style={{ fontSize: 13, color: '#86869A', marginBottom: 16 }}>
              {tx.listenBody}
            </div>
            {listenQuestions.map((q, i) => (
              <label key={i} style={{ display: 'block', marginBottom: 12 }}>
                <span style={{ display: 'block', fontSize: 13, color: '#D6D6E2', marginBottom: 6 }}>{q}</span>
                <textarea
                  className="cr-input"
                  rows={2}
                  value={listenAnswers[i] || ''}
                  onChange={(e) => setListenAnswers(prev => prev.map((a, j) => (j === i ? e.target.value : a)))}
                  style={{ width: '100%', resize: 'vertical' }}
                />
              </label>
            ))}
            <div style={{ display: 'flex', gap: 10, justifyContent: 'flex-end', marginTop: 8 }}>
              <button type="button" className="cr-btn cr-btn-ghost" onClick={() => { setShowListening(false); void handleGenerate({ skipListening: true }); }}>
                {tx.listenSkip}
              </button>
              <button
                type="button"
                className="cr-btn"
                style={{ background: 'linear-gradient(180deg, #6B5CFF, #4F3DFF)', color: '#fff' }}
                onClick={() => {
                  const answered = listenQuestions
                    .map((q, i) => ({ q, a: (listenAnswers[i] || '').trim() }))
                    .filter(x => x.a)
                  const extra = answered.map(x => `${x.q} ${x.a}`).join('\n')
                  const merged = extra ? `${description.trim()}\n\n${extra}` : description
                  setShowListening(false)
                  if (extra) setDescription(merged)
                  void handleGenerate({ skipListening: true, descriptionOverride: merged })
                }}
              >
                {tx.continue}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Limit Reached Modal */}
      {limitModalData && (
        <LimitReachedModal
          show={showLimitModal}
          onClose={() => setShowLimitModal(false)}
          resourceType={limitModalData.resourceType}
          currentUsage={limitModalData.currentUsage}
          limit={limitModalData.limit}
          canBuyAddon={limitModalData.canBuyAddon}
          addonPrice={limitModalData.addonPrice}
        />
      )}
    </div>
  )
}
