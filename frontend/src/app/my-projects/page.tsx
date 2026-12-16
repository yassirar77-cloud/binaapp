'use client'

import { useState, useEffect, useRef } from 'react'
import toast from 'react-hot-toast'
import { useRouter } from 'next/navigation'
import Link from 'next/link'
import { ArrowLeft } from 'lucide-react'
import { getApiAuthToken, getCurrentUser, getStoredToken, signOut } from '@/lib/supabase'
import {
  canPublishToSubdomain,
  cleanSubdomainInput,
  defaultMode,
  defaultTarget,
  draftFromQuery,
  liveTargets,
  newSubdomainNote,
  newSubdomainPublishBody,
  ownLiveSiteOn,
  replaceErrorMessage,
  replacePublishBody,
  replaceWarning,
  subdomainCandidates,
  subdomainFormatError,
  suggestedSubdomain,
  targetLabel,
  type PublishMode,
} from '@/lib/draftPublish'
import {
  Button,
  Card,
  Badge,
  EmptyState,
  LoadingSpinner,
  Modal,
} from '@/components/ui'
import {
  DEFAULT_SITE_DOMAIN,
  SITE_DOMAINS,
  HAS_DOMAIN_CHOICE,
  hostOf,
  resolveSiteDomain,
  siteHost,
  siteUrl,
} from '@/lib/siteDomains'

const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'https://binaapp-backend.onrender.com'

/** Whether a subdomain is free: true / false, or null when it could not be
 *  asked (offline, server error) — the publish call still refuses a taken one. */
async function subdomainIsFree(subdomain: string): Promise<boolean | null> {
  try {
    const res = await fetch(`${API_BASE}/api/subdomain/check/${encodeURIComponent(subdomain)}`)
    const data = await res.json().catch(() => null)
    if (!res.ok || !data || data.error) return null
    return data.available !== false
  } catch {
    return null
  }
}

/** The state of the live check on the typed subdomain. */
type SubdomainCheck = 'idle' | 'checking' | 'free' | 'taken' | 'unknown'

interface Website {
  id: string
  business_name: string
  subdomain: string | null
  full_url: string | null
  /** One of SITE_DOMAINS (migration 061). */
  site_domain?: string | null
  status: string
  created_at: string
  published_at: string | null
  /** A generated draft that can be published: to its own subdomain, or over a live site. */
  replaceable_draft?: boolean
  /** For such a draft: the address asked for at generation, or one from its name. */
  suggested_subdomain?: string | null
}

interface User {
  id: string
  email: string
  full_name?: string
}

export default function MyProjectsPage() {
  const router = useRouter()
  const [loading, setLoading] = useState(true)
  const [websites, setWebsites] = useState<Website[]>([])
  const [user, setUser] = useState<User | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<Website | null>(null)
  // "Terbitkan ke subdomain": which draft, and where it goes — a subdomain
  // of its own ('new') or over one of my live sites ('replace').
  const [publishDraft, setPublishDraft] = useState<Website | null>(null)
  const [publishMode, setPublishMode] = useState<PublishMode>('new')
  const [publishSubdomain, setPublishSubdomain] = useState('')
  const [subdomainCheck, setSubdomainCheck] = useState<SubdomainCheck>('idle')
  const [publishTargetId, setPublishTargetId] = useState<string>('')
  const [publishConfirmed, setPublishConfirmed] = useState(false)
  const [publishing, setPublishing] = useState(false)
  // Only the newest check may set the result.
  const checkSeq = useRef(0)
  const openSeq = useRef(0)
  // The ?publish=<id> link opens its dialog on the first load only.
  const publishLinkOpened = useRef(false)
  // The merchant has edited the address: stop suggesting one.
  const subdomainTyped = useRef(false)

  // Live check of the typed subdomain, a moment after the typing stops.
  useEffect(() => {
    if (!publishDraft || publishMode !== 'new') return
    const sub = publishSubdomain
    const seq = ++checkSeq.current
    if (subdomainFormatError(sub)) {
      setSubdomainCheck('idle')
      return
    }
    if (ownLiveSiteOn(sub, websites)) {
      setSubdomainCheck('taken')
      return
    }
    setSubdomainCheck('checking')
    const timer = setTimeout(async () => {
      const free = await subdomainIsFree(sub)
      if (seq !== checkSeq.current) return
      setSubdomainCheck(free === null ? 'unknown' : free ? 'free' : 'taken')
    }, 400)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [publishDraft, publishMode, publishSubdomain])

  useEffect(() => {
    checkAuthAndGetWebsites()
  }, [])

  async function checkAuthAndGetWebsites() {
    try {
      setLoading(true)
      const token = getStoredToken()
      const currentUser = await getCurrentUser()

      if (!token || !currentUser) {
        router.push('/login')
        return
      }

      setUser(currentUser as User)

      const response = await fetch(`${API_BASE}/api/v1/websites/`, {
        headers: {
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
      })

      if (response.status === 401) {
        router.push('/login')
        return
      }

      if (response.ok) {
        const data: Website[] = (await response.json()) || []
        setWebsites(data)
        // From the dashboard's "Terbitkan ke subdomain" banner
        // (/my-projects?publish=<draft id>): open that draft's dialog —
        // once. The list is reloaded after a publish, and a draft that
        // replaced a live site is still a draft: the dialog came back up.
        const fromLink =
          typeof window !== 'undefined' && !publishLinkOpened.current
            ? draftFromQuery(window.location.search, data)
            : null
        publishLinkOpened.current = true
        if (fromLink) openPublishToSubdomain(fromLink as Website, data)
      } else {
        setWebsites([])
      }
    } catch (error) {
      console.error('Error:', error)
      setWebsites([])
    } finally {
      setLoading(false)
    }
  }

  async function deleteWebsite(site: Website) {
    try {
      setDeleting(site.id)
      const token = getStoredToken()
      if (!token) {
        router.push('/login')
        return
      }

      const response = await fetch(`${API_BASE}/api/v1/websites/${site.id}`, {
        method: 'DELETE',
        headers: {
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
      })

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({ detail: 'Unknown error' }))
        throw new Error(errorData.detail || `HTTP ${response.status}`)
      }

      setWebsites((prev) => prev.filter((w) => w.id !== site.id))
      setConfirmDelete(null)
    } catch (error) {
      console.error('Error deleting website:', error)
      const errorMessage = error instanceof Error ? error.message : 'Unknown error'
      toast.error(`Ralat memadam website: ${errorMessage}`)
    } finally {
      setDeleting(null)
    }
  }

  function openPublishToSubdomain(draft: Website, sites: Website[] = websites) {
    const targets = liveTargets(sites)
    const target = defaultTarget(draft, targets)
    const suggestion = suggestedSubdomain(draft)
    setPublishDraft(draft)
    // A new business gets its own address; only a new version of a business
    // that is already live starts on "replace".
    setPublishMode(defaultMode(draft, targets))
    setPublishSubdomain(suggestion)
    subdomainTyped.current = false
    setSubdomainCheck('idle')
    setPublishTargetId(target?.id || '')
    setPublishConfirmed(false)
    void offerFreeSubdomain(suggestion, sites)
  }

  // When the suggested address is taken, offer the next free one (-2, -3)
  // rather than opening on an error. Stops once the merchant types, or
  // another draft's dialog is opened.
  async function offerFreeSubdomain(suggestion: string, sites: Website[]) {
    const opened = ++openSeq.current
    for (const candidate of subdomainCandidates(suggestion)) {
      if (subdomainFormatError(candidate)) return
      const free = ownLiveSiteOn(candidate, sites) ? false : await subdomainIsFree(candidate)
      if (subdomainTyped.current || opened !== openSeq.current) return
      if (free !== false) {
        setPublishSubdomain(candidate)
        return
      }
    }
  }

  async function publishDraftToSubdomain() {
    const draft = publishDraft
    if (!draft) return
    const target = publishMode === 'replace' ? websites.find((w) => w.id === publishTargetId) : undefined
    if (publishMode === 'replace' && (!target || !publishConfirmed)) return
    if (publishMode === 'new' && (subdomainFormatError(publishSubdomain) || subdomainCheck === 'taken')) return
    try {
      setPublishing(true)
      const token = await getApiAuthToken()
      if (!token) {
        router.push('/login')
        return
      }
      const response = await fetch(`${API_BASE}/api/publish`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify(
          target ? replacePublishBody(draft.id, target.id) : newSubdomainPublishBody(draft.id, publishSubdomain),
        ),
      })
      const data = await response.json().catch(() => null)
      if (!response.ok || data?.success === false) {
        if (!target && (data?.error === 'subdomain_taken' || data?.error === 'subdomain_in_use')) setSubdomainCheck('taken')
        throw new Error(replaceErrorMessage(response.status, data))
      }
      const url =
        data?.url ||
        (target ? target.full_url || siteUrl(target.subdomain || '', target.site_domain) : siteUrl(publishSubdomain))
      setPublishDraft(null)
      toast.success(`Diterbitkan ke ${hostOf(url) || url}`, { duration: 6000 })
      window.open(url, '_blank', 'noopener')
      await checkAuthAndGetWebsites()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Gagal menerbitkan. Sila cuba lagi.')
    } finally {
      setPublishing(false)
    }
  }

  async function handleLogout() {
    await signOut()
    router.push('/')
  }

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-ink-050">
        <LoadingSpinner />
      </div>
    )
  }

  if (!user) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-ink-050">
        <div className="text-center">
          <h1 className="text-2xl font-semibold text-ink-900 mb-3 tracking-tight">Sila log masuk</h1>
          <Link href="/login">
            <Button variant="primary">Log masuk</Button>
          </Link>
        </div>
      </div>
    )
  }

  const publishedCount = websites.filter((w) => w.status === 'published').length
  const draftCount = websites.length - publishedCount

  return (
    <div className="min-h-screen bg-ink-050 font-geist text-ink-900">
      {/* Header */}
      <header className="bg-white/80 backdrop-blur-md border-b border-ink-200/80 sticky top-0 z-40">
        <nav className="max-w-6xl mx-auto px-6 h-16 flex items-center justify-between">
          {/* Mobile: explicit back-to-dashboard (desktop nav below is hidden on mobile) */}
          <Link
            href="/dashboard"
            aria-label="Kembali ke Dashboard"
            className="md:hidden inline-flex min-h-[44px] items-center gap-1.5 text-sm font-medium text-ink-500 hover:text-ink-900 transition-colors"
          >
            <ArrowLeft className="h-5 w-5 shrink-0" />
            Dashboard
          </Link>
          {/* Desktop: brand logo returns a signed-in owner to the dashboard */}
          <Link href="/dashboard" className="hidden md:flex items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-brand-500 text-white text-sm font-bold tracking-tight">
              B
            </span>
            <span className="text-base font-semibold tracking-tight">BinaApp</span>
          </Link>
          <div className="hidden md:flex items-center gap-1">
            <NavLink href="/my-projects" active>
              Projek
            </NavLink>
            <NavLink href="/create">Bina baharu</NavLink>
            <NavLink href="/dashboard/billing">Langganan</NavLink>
            <NavLink href="/profile">Profil</NavLink>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={handleLogout}
              className="text-sm text-ink-500 hover:text-ink-900 transition-colors"
            >
              Log keluar
            </button>
          </div>
        </nav>
      </header>

      <main className="max-w-6xl mx-auto px-6 py-10 md:py-14">
        {/* Page header */}
        <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-6 mb-10">
          <div>
            <h1 className="text-3xl md:text-4xl font-semibold tracking-tight text-ink-900">
              Projek saya
            </h1>
            <p className="text-ink-500 mt-2 text-sm">
              {websites.length === 0
                ? 'Tiada projek lagi — bina yang pertama anda di bawah.'
                : `${websites.length} projek · ${publishedCount} live · ${draftCount} draf`}
            </p>
          </div>
          {websites.length > 0 && (
            <Link href="/create">
              <Button
                variant="primary"
                size="md"
                leftIcon={
                  <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v16m8-8H4" />
                  </svg>
                }
              >
                Bina projek baharu
              </Button>
            </Link>
          )}
        </div>

        {/* Stats row */}
        {websites.length > 0 && (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-10">
            <StatCard label="Jumlah projek" value={websites.length} />
            <StatCard label="Live" value={publishedCount} accent="ok" />
            <StatCard label="Draf" value={draftCount} accent="warn" />
          </div>
        )}

        {/* Project list */}
        {websites.length === 0 ? (
          <EmptyState
            title="Mula bina projek pertama"
            description="Bina laman web profesional dalam minit, dengan AI. Pilih satu templat atau mula dari kosong."
            action={
              <Link href="/create">
                <Button variant="primary" size="lg">
                  Bina laman web
                </Button>
              </Link>
            }
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
            {websites.map((website) => (
              <ProjectCard
                key={website.id}
                website={website}
                deleting={deleting === website.id}
                onDelete={() => setConfirmDelete(website)}
                onDomainChanged={checkAuthAndGetWebsites}
                onPublishToSubdomain={
                  canPublishToSubdomain(website, websites) ? () => openPublishToSubdomain(website) : undefined
                }
              />
            ))}
          </div>
        )}
      </main>

      {/* Publish a draft: to its own subdomain, or over a live site */}
      <Modal
        open={!!publishDraft}
        onClose={() => !publishing && setPublishDraft(null)}
        title="Terbitkan ke subdomain"
        description={publishDraft ? `Pilih alamat untuk draf "${publishDraft.business_name}".` : ''}
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setPublishDraft(null)} disabled={publishing}>
              Batal
            </Button>
            <Button
              variant="primary"
              loading={publishing}
              disabled={
                publishMode === 'replace'
                  ? !publishConfirmed || !publishTargetId
                  : !!subdomainFormatError(publishSubdomain) || subdomainCheck === 'taken' || subdomainCheck === 'checking'
              }
              onClick={publishDraftToSubdomain}
            >
              Terbitkan
            </Button>
          </>
        }
      >
        {publishDraft && (
          <div className="space-y-4 text-sm text-ink-700">
            {liveTargets(websites).length > 0 && (
              <div role="radiogroup" aria-label="Ke mana draf ini diterbitkan" className="grid grid-cols-2 gap-1 rounded-lg bg-ink-100 p-1">
                {([
                  ['new', 'Subdomain baharu'],
                  ['replace', 'Ganti laman langsung'],
                ] as [PublishMode, string][]).map(([mode, label]) => (
                  <button
                    key={mode}
                    type="button"
                    role="radio"
                    aria-checked={publishMode === mode}
                    disabled={publishing}
                    onClick={() => {
                      setPublishMode(mode)
                      setPublishConfirmed(false)
                    }}
                    className={
                      'min-h-[40px] rounded-md px-2 py-1.5 text-xs font-medium transition-colors ' +
                      (publishMode === mode ? 'bg-white text-ink-900 shadow-sm' : 'text-ink-500 hover:text-ink-900')
                    }
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}

            {publishMode === 'new' ? (
              <>
                <label className="block">
                  <span className="block text-xs font-medium text-ink-500 mb-1">Subdomain baharu</span>
                  <span className="flex items-stretch rounded-lg border border-ink-200 bg-white focus-within:border-brand-500">
                    <input
                      type="text"
                      inputMode="url"
                      autoCapitalize="none"
                      autoCorrect="off"
                      spellCheck={false}
                      value={publishSubdomain}
                      onChange={(e) => {
                        subdomainTyped.current = true
                        setPublishSubdomain(cleanSubdomainInput(e.target.value))
                      }}
                      placeholder="nama-kedai"
                      aria-label="Subdomain baharu"
                      aria-describedby="publish-subdomain-status"
                      className="min-w-0 flex-1 rounded-l-lg bg-transparent px-3 py-2 text-sm text-ink-900 outline-none"
                    />
                    <span className="flex items-center rounded-r-lg border-l border-ink-200 bg-ink-050 px-3 text-xs text-ink-500">
                      .{DEFAULT_SITE_DOMAIN}
                    </span>
                  </span>
                </label>
                <p id="publish-subdomain-status" aria-live="polite" className="text-xs min-h-[1rem]">
                  {(() => {
                    const formatError = subdomainFormatError(publishSubdomain)
                    if (formatError) return <span className="text-err-500">{formatError}</span>
                    const mine = ownLiveSiteOn(publishSubdomain, websites)
                    if (mine)
                      return (
                        <span className="text-err-500">
                          {siteHost(publishSubdomain)} ialah laman langsung anda &quot;{mine.business_name}&quot;. Pilih nama
                          lain, atau{' '}
                          <button
                            type="button"
                            className="underline font-medium"
                            onClick={() => {
                              setPublishTargetId(mine.id)
                              setPublishConfirmed(false)
                              setPublishMode('replace')
                            }}
                          >
                            gantikan laman itu
                          </button>
                          .
                        </span>
                      )
                    if (subdomainCheck === 'checking') return <span className="text-ink-400">Menyemak…</span>
                    if (subdomainCheck === 'taken')
                      return <span className="text-err-500">{siteHost(publishSubdomain)} sudah digunakan. Cuba nama lain.</span>
                    if (subdomainCheck === 'free')
                      return <span className="text-ok-500">{siteHost(publishSubdomain)} tersedia.</span>
                    return null
                  })()}
                </p>
                {!subdomainFormatError(publishSubdomain) && subdomainCheck !== 'taken' && (
                  <p className="rounded-lg bg-ink-050 border border-ink-200 px-3 py-2 text-ink-800">
                    {newSubdomainNote(publishDraft, publishSubdomain)}
                  </p>
                )}
              </>
            ) : (
              <>
                <label className="block">
                  <span className="block text-xs font-medium text-ink-500 mb-1">Subdomain yang akan diganti</span>
                  <select
                    value={publishTargetId}
                    onChange={(e) => {
                      setPublishTargetId(e.target.value)
                      setPublishConfirmed(false)
                    }}
                    className="w-full rounded-lg border border-ink-200 bg-white px-3 py-2 text-sm text-ink-900"
                    aria-label="Subdomain yang akan diganti"
                  >
                    {liveTargets(websites).map((t) => (
                      <option key={t.id} value={t.id}>
                        {targetLabel(t)}
                      </option>
                    ))}
                  </select>
                </label>
                {(() => {
                  const target = websites.find((w) => w.id === publishTargetId)
                  return target ? (
                    <p className="rounded-lg bg-warn-500/10 border border-warn-500/30 px-3 py-2 text-ink-800">
                      {replaceWarning(publishDraft, target)}
                    </p>
                  ) : null
                })()}
                <label className="flex items-start gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={publishConfirmed}
                    onChange={(e) => setPublishConfirmed(e.target.checked)}
                    className="mt-0.5"
                  />
                  <span>Saya faham, gantikan halaman langsung dengan draf ini.</span>
                </label>
              </>
            )}
          </div>
        )}
      </Modal>

      {/* Delete confirmation */}
      <Modal
        open={!!confirmDelete}
        onClose={() => setConfirmDelete(null)}
        title="Padam projek?"
        description={
          confirmDelete
            ? `"${confirmDelete.business_name}" beserta semua kandungan, menu, dan data berkaitan akan dipadam secara kekal. Tindakan ini tidak boleh dibatalkan.`
            : ''
        }
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmDelete(null)}>
              Batal
            </Button>
            <Button
              variant="danger"
              loading={!!deleting}
              onClick={() => confirmDelete && deleteWebsite(confirmDelete)}
            >
              Padam projek
            </Button>
          </>
        }
      >
        <div className="text-sm text-ink-600">
          Untuk meneruskan, klik <span className="font-medium text-ink-900">Padam projek</span>. Anda
          tidak akan dapat memulihkan data ini.
        </div>
      </Modal>
    </div>
  )
}

/* ------------------------------------------------------------------ */

function NavLink({
  href,
  children,
  active,
}: {
  href: string
  children: React.ReactNode
  active?: boolean
}) {
  return (
    <Link
      href={href}
      className={
        'px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ' +
        (active
          ? 'text-ink-900 bg-ink-100'
          : 'text-ink-500 hover:text-ink-900 hover:bg-ink-050')
      }
    >
      {children}
    </Link>
  )
}

function StatCard({
  label,
  value,
  accent,
}: {
  label: string
  value: number | string
  accent?: 'ok' | 'warn'
}) {
  const accentClass =
    accent === 'ok'
      ? 'text-ok-500'
      : accent === 'warn'
        ? 'text-warn-500'
        : 'text-ink-900'
  return (
    <Card padding="md">
      <p className="text-xs uppercase tracking-wider text-ink-400 font-medium">{label}</p>
      <p className={`mt-2 text-3xl font-semibold tracking-tight ${accentClass}`}>{value}</p>
    </Card>
  )
}

function ProjectCard({
  website,
  deleting,
  onDelete,
  onPublishToSubdomain,
  onDomainChanged,
}: {
  website: Website
  deleting: boolean
  onDelete: () => void
  onDomainChanged?: () => void | Promise<void>
  /** Present on a generated draft that can be published from here. */
  onPublishToSubdomain?: () => void
}) {
  const isLive = website.status === 'published'
  const liveUrl = website.full_url || (website.subdomain ? siteUrl(website.subdomain, website.site_domain) : null)
  const [switchingDomain, setSwitchingDomain] = useState(false)

  // Move a live site between SITE_DOMAINS entries. Same subdomain; the
  // old address keeps working and redirects to the new one.
  const changeDomain = async (domain: string) => {
    if (domain === resolveSiteDomain(website.site_domain)) return
    try {
      setSwitchingDomain(true)
      const token = await getApiAuthToken()
      if (!token) throw new Error('Sila log masuk semula.')
      const response = await fetch(`${API_BASE}/api/v1/websites/${website.id}/domain`, {
        method: 'PATCH',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ site_domain: domain }),
      })
      const data = await response.json().catch(() => null)
      if (!response.ok) throw new Error(data?.detail || 'Gagal menukar domain.')
      toast.success(`Laman kini di ${hostOf(data?.url) || domain}`)
      await onDomainChanged?.()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Gagal menukar domain.')
    } finally {
      setSwitchingDomain(false)
    }
  }
  const initials = website.business_name
    .split(' ')
    .map((s) => s[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()

  return (
    <Card padding="none" interactive className="overflow-hidden flex flex-col">
      {/* Preview */}
      <div className="relative h-36 bg-gradient-to-br from-ink-100 to-ink-050 border-b border-ink-200/80 flex items-center justify-center">
        <div className="absolute top-3 right-3">
          <Badge color={isLive ? 'green' : 'gray'}>
            <span className={`h-1.5 w-1.5 rounded-full ${isLive ? 'bg-ok-500' : 'bg-ink-400'}`} />
            {isLive ? 'Live' : 'Draf'}
          </Badge>
        </div>
        <span className="text-2xl font-semibold tracking-tight text-ink-400">{initials}</span>
      </div>

      {/* Body */}
      <div className="p-5 flex-1 flex flex-col">
        <h3 className="text-base font-semibold text-ink-900 tracking-tight truncate">
          {website.business_name}
        </h3>
        {website.subdomain ? (
          <a
            href={liveUrl || '#'}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-1 text-xs text-brand-600 hover:text-brand-700 truncate block"
          >
            {hostOf(liveUrl) || siteHost(website.subdomain, website.site_domain)}
          </a>
        ) : (
          <p className="mt-1 text-xs text-ink-400">Belum diterbitkan</p>
        )}
        {isLive && website.subdomain && HAS_DOMAIN_CHOICE && (
          <label className="mt-2 flex items-center gap-2 text-xs text-ink-500">
            Domain
            <select
              value={resolveSiteDomain(website.site_domain)}
              disabled={switchingDomain}
              onChange={(e) => changeDomain(e.target.value)}
              className="rounded-md border border-ink-200 bg-white px-2 py-1 text-xs text-ink-800 disabled:opacity-50"
            >
              {SITE_DOMAINS.map((d) => (
                <option key={d} value={d}>.{d}</option>
              ))}
            </select>
          </label>
        )}
        <p className="mt-2 text-xs text-ink-400">
          Dibuat {new Date(website.created_at).toLocaleDateString('ms-MY', {
            day: 'numeric',
            month: 'short',
            year: 'numeric',
          })}
        </p>

        {onPublishToSubdomain && (
          <div className="mt-4">
            <Button variant="primary" size="sm" fullWidth onClick={onPublishToSubdomain}>
              Terbitkan ke subdomain
            </Button>
          </div>
        )}

        <div className="mt-4 pt-4 border-t border-ink-100 flex items-center gap-2">
          <Link href={`/editor/${website.id}`} className="flex-1">
            <Button variant="secondary" size="sm" fullWidth>
              Edit
            </Button>
          </Link>
          {isLive && liveUrl && (
            <a href={liveUrl} target="_blank" rel="noopener noreferrer" className="flex-1">
              <Button variant="subtle" size="sm" fullWidth>
                Lihat live
              </Button>
            </a>
          )}
          <button
            onClick={(e) => {
              e.preventDefault()
              e.stopPropagation()
              onDelete()
            }}
            disabled={deleting}
            aria-label="Padam projek"
            className="h-8 w-8 inline-flex items-center justify-center rounded-lg text-ink-400 hover:text-err-500 hover:bg-err-500/10 transition-colors disabled:opacity-50"
          >
            <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.8} viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6M1 7h22M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3"
              />
            </svg>
          </button>
        </div>
      </div>
    </Card>
  )
}
