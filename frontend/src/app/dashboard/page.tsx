/**
 * Dashboard Page - Project Management
 * Redesigned with new dark-theme dashboard components (B1–B5)
 */

'use client'

import { useState, useEffect } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import toast from 'react-hot-toast'
import { Sparkles, Truck, MapPin } from 'lucide-react'
import { API_BASE_URL } from '@/lib/env'
import { supabase, getStoredToken, getCurrentUser } from '@/lib/supabase'
import { User } from '@supabase/supabase-js'
import { SubscriptionExpiredBanner } from '@/components/SubscriptionExpiredBanner'
import { LimitReachedModal } from '@/components/LimitReachedModal'
import { checkCreateWebsiteAllowed, getWebsiteLimit } from '@/lib/quota'
// New dashboard components
import DashboardHeader from '@/components/dashboard-new/DashboardHeader'
import DashboardGreeting from '@/components/dashboard-new/DashboardGreeting'
import DashboardFooter from '@/components/dashboard-new/DashboardFooter'
import HeroStats, {
  type SalesData,
  type OrdersData,
  type CommissionData,
} from '@/components/dashboard-new/HeroStats'
import PrimaryActions, { type ActionItem } from '@/components/dashboard-new/PrimaryActions'
import WebsitesSection, { type WebsiteItem } from '@/components/dashboard-new/WebsitesSection'
import ActivityFeed, { type ActivityEvent } from '@/components/dashboard-new/ActivityFeed'
import DashboardUsageWidget from '@/components/dashboard-new/DashboardUsageWidget'
import { usePlanFeatures } from '@/hooks/usePlanFeatures'
import MobileDashboard, { type MobileStat } from '@/components/dashboard-new/MobileDashboard'
import DraftPublishBanner from '@/components/dashboard-new/DraftPublishBanner'
import ReportIssueModal from '@/components/dashboard-new/ReportIssueModal'
import { isIssueReportKnownDisabled } from '@/lib/issueReport'
import '@/components/dashboard-new/dashboard.css'
import { siteHost, siteUrl } from '@/lib/siteDomains'

interface Project {
  id: string
  name: string
  subdomain: string
  url: string
  created_at: string
  published_at?: string
  published_url?: string
  site_domain?: string | null
}

export default function DashboardPage() {
  const router = useRouter()
  const { hasRiderFeatures } = usePlanFeatures()
  const [user, setUser] = useState<User | null>(null)
  const [projects, setProjects] = useState<Project[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  // The site list itself failed to load (as opposed to a delete failing):
  // the banner then offers "Cuba lagi" instead of leaving a dead end.
  const [loadFailed, setLoadFailed] = useState(false)
  const [deleteConfirm, setDeleteConfirm] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [showLimitModal, setShowLimitModal] = useState(false)
  const [limitModalData, setLimitModalData] = useState<{
    resourceType: 'website' | 'menu_item' | 'ai_hero' | 'ai_image' | 'zone' | 'rider'
    currentUsage: number
    limit: number | null
    canBuyAddon: boolean
    addonPrice: number
  }>({
    resourceType: 'website',
    currentUsage: 0,
    limit: 0,
    canBuyAddon: false,
    addonPrice: 0
  })
  const [planLimit, setPlanLimit] = useState<number | null>(null)
  const [checkingCreate, setCheckingCreate] = useState(false)
  // Report Issue (flag-gated: ISSUE_REPORT_ENABLED). Buttons render
  // optimistically; the first 404 from the endpoint marks the feature
  // disabled for the session and hides them everywhere.
  const [reportSite, setReportSite] = useState<{ id: string; name: string } | null>(null)
  const [reportDisabled, setReportDisabled] = useState(false)

  useEffect(() => {
    setReportDisabled(isIssueReportKnownDisabled())
  }, [])

  useEffect(() => {
    loadProjects()
    // Warm the route chunks users most often click through to — the dashboard
    // navigates imperatively (router.push), which doesn't prefetch like <Link>.
    router.prefetch('/create')
    router.prefetch('/dashboard/billing')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const loadProjects = async () => {
    if (!supabase) {
      setLoading(false)
      return
    }

    setLoading(true)
    setError('')
    setLoadFailed(false)

    try {
      // Auth check — aligned with /my-projects pattern
      const token = getStoredToken()
      const currentUser = await getCurrentUser()

      if (!token || !currentUser) {
        router.push('/login')
        return
      }

      setUser(currentUser as User)

      const client = supabase
      const fetchWebsites = () =>
        client
          .from('websites')
          // Only what the cards show. select('*') also downloaded every
          // site's full HTML (about 60 KB each) just to list their names.
          .select('id, name, subdomain, published_url, public_url, site_domain, created_at, updated_at')
          .eq('user_id', currentUser.id)
          // Most recently worked-on first. Publishing to a subdomain the
          // merchant already owns UPDATES that row and keeps its original
          // created_at, so ordering by created_at filed a site published a
          // minute ago as if it were months old — buried dozens of cards
          // down and read by the merchant as "it never saved". updated_at
          // is written on every publish; created_at only breaks ties.
          .order('updated_at', { ascending: false })
          .order('created_at', { ascending: false })

      // Fetch projects and plan limit in parallel — both only need the user id
      const [first, planLimitResult] = await Promise.all([
        fetchWebsites(),
        // Plan limit is non-critical for display widgets — swallow failures
        getWebsiteLimit(currentUser.id).catch(() => null)
      ])

      // One quiet second try: a phone coming back from the mail app (to read
      // the sign-up code) often fails the first request it makes.
      let { data, error: supabaseError } = first
      if (supabaseError) {
        console.error('Error fetching projects (retrying once):', supabaseError)
        await new Promise((resolve) => setTimeout(resolve, 800))
        ;({ data, error: supabaseError } = await fetchWebsites())
      }

      if (supabaseError) {
        console.error('Error fetching projects:', supabaseError)
        setLoadFailed(true)
        throw new Error('Senarai website tidak dapat dimuatkan. Sila cuba lagi.')
      }

      // Transform to Project interface
      const transformedProjects: Project[] = (data || []).map((website: any) => ({
        id: website.id,
        name: website.name || 'Untitled Project',
        subdomain: website.subdomain || '',
        url: website.published_url || website.public_url || siteUrl(website.subdomain, website.site_domain),
        site_domain: website.site_domain,
        created_at: website.created_at,
        published_at: website.updated_at,
        published_url: website.published_url
      }))

      setProjects(transformedProjects)

      // Warm the editor route chunk so "Edit" opens instantly.
      if (transformedProjects.length > 0) {
        router.prefetch(`/editor/${transformedProjects[0].id}`)
      }

      // Plan limit for display widgets (non-critical) — fetched in parallel above.
      if (planLimitResult) {
        setPlanLimit(planLimitResult.limit)
      }
    } catch (err: any) {
      console.error('Load projects error:', err)
      setError(err.message || 'Senarai website tidak dapat dimuatkan. Sila cuba lagi.')
    } finally {
      setLoading(false)
    }
  }

  const handleDelete = async (projectId: string) => {
    // The card's inline "Pasti?" confirm is the single confirmation step —
    // this handler only runs after the user has confirmed there.
    if (!supabase) return

    setDeleting(projectId)
    setError('')

    try {
      const { error: deleteError } = await supabase
        .from('websites')
        .delete()
        .eq('id', projectId)

      if (deleteError) throw deleteError

      // Remove from list
      setProjects(projects.filter(p => p.id !== projectId))
      setDeleteConfirm(null)
    } catch (err: any) {
      console.error('Delete error:', err)
      setError(err.message || 'Failed to delete project')
    } finally {
      setDeleting(null)
    }
  }

  const handleLogout = async () => {
    if (!supabase) return
    try {
      await supabase.auth.signOut()
      setUser(null)
      router.push('/')
    } catch (error) {
      console.error('Logout error:', error)
    }
  }

  const handleCreateWebsiteClick = async () => {
    if (!user) {
      router.push('/create')
      return
    }
    // Instant feedback: the quota check is a network round trip — show a
    // loading toast immediately and block double-clicks while it runs.
    if (checkingCreate) return
    setCheckingCreate(true)
    const toastId = toast.loading('Sekejap...')

    try {
      const quota = await checkCreateWebsiteAllowed()
      if (quota.requiresRenewal) {
        router.push('/dashboard/billing')
        return
      }
      // Treat unlimited / unknown-limit / allowed the same: let them proceed.
      // Backend will still enforce on the actual create POST.
      if (quota.allowed || quota.unlimited || quota.limit === null) {
        router.push('/create')
        return
      }
      setLimitModalData({
        resourceType: 'website',
        currentUsage: quota.currentUsage,
        // Show the capacity the user actually owns (plan + purchased slots),
        // not the bare plan limit — "3/3" is a full account, "3/1" reads as
        // if two paid slots had vanished.
        limit: quota.totalAllowed ?? quota.limit,
        canBuyAddon: quota.canBuyAddon,
        addonPrice: quota.addonPrice ?? 5,
      })
      setShowLimitModal(true)
    } catch (err) {
      console.error('Limit check failed:', err)
      router.push('/create') // Fail open (backend will still block)
    } finally {
      toast.dismiss(toastId)
      setCheckingCreate(false)
    }
  }

  const formatDate = (dateString: string) => {
    try {
      const date = new Date(dateString)
      return date.toLocaleDateString('en-MY', {
        year: 'numeric',
        month: 'short',
        day: 'numeric'
      })
    } catch {
      return 'Unknown'
    }
  }

  // ── Data mapping for new dashboard components ──

  const displayName = user?.user_metadata?.full_name || user?.email?.split('@')[0] || 'Pengguna'
  const businessName = projects[0]?.name || 'Perniagaan Anda'

  // Map projects → WebsiteItem for new components
  const websiteItems: WebsiteItem[] = projects.map((p) => ({
    id: p.id,
    name: p.name,
    subdomain: siteHost(p.subdomain, p.site_domain),
    status: p.published_at ? 'published' : 'draft',
    orders: 0,   // TODO: wire real order counts per website
    views: '—',  // TODO: wire real analytics per website
  }))

  // TODO: Replace mock data below with real Supabase queries
  const mockSales: SalesData = {
    amount: '0',
    currencyPrefix: 'RM',
    deltaPercent: '0%',
    deltaDirection: 'up',
    barPoints: [0, 0, 0, 0, 0, 0, 0].map((v) => ({ value: v })),
    dayLabels: ['I', 'S', 'R', 'K', 'J', 'S', 'A'],
  }

  const mockOrders: OrdersData = {
    count: 0,
    statusBreakdown: [
      { label: 'Masak', count: 0, color: '#F59E0B' },
      { label: 'Hantar', count: 0, color: '#3B82F6' },
      { label: 'Siap', count: 0, color: '#22C08F' },
    ],
  }

  const mockCommission: CommissionData = {
    amount: '0',
    currencyPrefix: 'RM',
    subtitle: 'berbanding platform lain',
    calcLine1: '0% komisen · RM 0 jimat',
    calcLine2: 'vs 30% di platform lain',
    ytdLabel: 'Tahun ini',
    ytdAmount: 'RM 0',
  }

  // Rider/GPS ops are a Bisnes (pro) feature. false → locked card with a
  // Bisnes badge; click routes to billing (same as every other upgrade CTA
  // on this page). null (unknown) stays unlocked; backend still enforces.
  const riderLocked = hasRiderFeatures === false

  const mockActions: ActionItem[] = [
    {
      icon: <Truck size={20} />,
      title: 'Urus Penghantaran',
      description: 'Tetapkan zon, harga, dan jadual penghantaran.',
      meta: { dotColor: '#3B82F6', label: '0 zon aktif' },
      hue: '#3B82F6',
      href: '/dashboard/penghantaran',
    },
    {
      icon: <MapPin size={20} />,
      title: 'Penghantar Live',
      description: 'Pantau lokasi penghantar secara real-time.',
      meta: {
        dotColor: riderLocked ? '#C7FF3D' : '#22C08F',
        label: riderLocked ? 'Pelan Bisnes' : '0 penghantar',
        pulse: !riderLocked,
      },
      hue: '#22C08F',
      href: '/dashboard/penghantar-live',
      locked: riderLocked,
      ...(riderLocked ? { onClick: () => router.push('/dashboard/billing') } : {}),
    },
    {
      icon: <Sparkles size={20} />,
      title: 'Reka Menu AI',
      description: 'Jana menu cantik secara automatik dengan AI.',
      meta: { dotColor: '#C7FF3D', label: 'AI sedia' },
      hue: '#C7FF3D',
      href: '/create',
      featured: true,
    },
  ]

  // TODO: Wire real activity events from order/website tables
  const mockActivityEvents: ActivityEvent[] = []

  const mobileStats: [MobileStat, MobileStat, MobileStat, MobileStat] = [
    { label: 'Jualan Hari Ini', value: 'RM 0', delta: { text: '0%', color: '#C7FF3D', icon: 'up' } },
    { label: 'Pesanan Baru', value: '0', pulse: true },
    { label: 'Komisen Dijimatkan', value: 'RM 0', featured: true },
    { label: 'Website Aktif', value: String(projects.length) },
  ]

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gray-50">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary-600"></div>
      </div>
    )
  }

  if (!user) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gray-50">
        <div className="text-center">
          <h1 className="text-2xl font-bold text-gray-800 mb-4">Please Log In</h1>
          <Link href="/login" className="text-primary-600 hover:underline">
            Log In
          </Link>
        </div>
      </div>
    )
  }

  return (
    <div className="dash-bg min-h-screen relative">
      {/* Ambient background effects */}
      <div className="dash-dotgrid" />
      <div className="dash-glow-top" />
      <div className="dash-glow-accent" />

      {/* Subscription Expired Banner — preserved */}
      <SubscriptionExpiredBanner />

      {/* New dark header */}
      <DashboardHeader
        userName={displayName}
        newOrdersCount={0}
        notificationCount={0}
        onLogout={handleLogout}
      />

      {/* Error message — preserved */}
      {error && (
        <div className="relative z-10 mx-auto max-w-7xl px-4 lg:px-6 mt-4">
          <div className="rounded-xl bg-red-500/10 border border-red-500/20 p-4 text-red-400 text-sm flex items-center justify-between gap-3">
            <span>{error}</span>
            {loadFailed && (
              <button
                type="button"
                onClick={loadProjects}
                disabled={loading}
                className="shrink-0 rounded-lg border border-red-400/40 px-3 py-1.5 font-semibold text-red-300 hover:bg-red-500/10 disabled:opacity-50"
              >
                Cuba lagi
              </button>
            )}
          </div>
        </div>
      )}

      {/* Generated drafts the merchant can publish over a live site */}
      <DraftPublishBanner />

      {/* ── Mobile layout (below md breakpoint) ── */}
      <MobileDashboard
        userName={displayName}
        businessName={businessName}
        ordersCount={0}
        stats={mobileStats}
        actions={mockActions}
        websites={websiteItems}
        activityEvents={mockActivityEvents}
        deleteConfirmId={deleteConfirm}
        deletingId={deleting}
        onCreateNew={handleCreateWebsiteClick}
        onView={(w) => window.open(`https://${w.subdomain}`, '_blank')}
        onEdit={(w) => router.push(`/editor/${w.id}`)}
        onDelete={(id) => setDeleteConfirm(id)}
        onDeleteConfirm={(id) => handleDelete(id)}
        onDeleteCancel={() => setDeleteConfirm(null)}
        onReportIssue={reportDisabled ? undefined : (w) => setReportSite({ id: w.id, name: w.name })}
        onUpgradeClick={() => router.push('/dashboard/billing')}
        onRenewClick={() => router.push('/dashboard/billing')}
        onLogout={handleLogout}
      />

      {/* ── Desktop layout (md and up) ── */}
      <main className="hidden md:block relative z-10 mx-auto max-w-7xl px-6 pb-12">
        <DashboardGreeting userName={displayName} businessName={businessName} />

        <HeroStats
          sales={mockSales}
          orders={mockOrders}
          commission={mockCommission}
          websites={{
            active: projects.length,
            limit: planLimit,
            planName: 'Semasa',
            onCreateNew: handleCreateWebsiteClick,
            onUpgradePlan: () => router.push('/dashboard/billing'),
          }}
        />

        <PrimaryActions actions={mockActions} />

        <WebsitesSection
          websites={websiteItems}
          planLimit={planLimit}
          deleteConfirmId={deleteConfirm}
          deletingId={deleting}
          onCreateNew={handleCreateWebsiteClick}
          onView={(w) => window.open(`https://${w.subdomain}`, '_blank')}
          onEdit={(w) => router.push(`/editor/${w.id}`)}
          onDelete={(id) => setDeleteConfirm(id)}
          onDeleteConfirm={(id) => handleDelete(id)}
          onDeleteCancel={() => setDeleteConfirm(null)}
          onReportIssue={reportDisabled ? undefined : (w) => setReportSite({ id: w.id, name: w.name })}
        />

        {/* TODO: Wire real activity events */}
        {mockActivityEvents.length > 0 && (
          <section className="mb-10">
            <h2 className="font-geist font-semibold text-lg text-white tracking-[-0.02em] mb-4">
              Aktiviti terkini
            </h2>
            <ActivityFeed events={mockActivityEvents} />
          </section>
        )}

        <DashboardFooter />
      </main>

      {/* Usage widget — desktop only (mobile has its own inline copy in MobileDashboard) */}
      <div className="hidden md:block">
        <DashboardUsageWidget
          onUpgradeClick={() => router.push('/dashboard/billing')}
          onRenewClick={() => router.push('/dashboard/billing')}
        />
      </div>

      {/* Report Issue modal (flag-gated: ISSUE_REPORT_ENABLED) */}
      {reportSite && (
        <ReportIssueModal
          websiteId={reportSite.id}
          websiteName={reportSite.name}
          onClose={() => setReportSite(null)}
          onGoToRegenerate={(id) => {
            setReportSite(null)
            // The regenerate action lives in the editor; after a granted
            // report the backend makes the next regenerate of this site
            // free automatically — this is a plain navigation.
            router.push(`/editor/${id}`)
          }}
          onFeatureDisabled={() => {
            setReportDisabled(true)
            setReportSite(null)
          }}
        />
      )}

      {/* Limit Reached Modal — preserved verbatim */}
      <LimitReachedModal
        show={showLimitModal}
        onClose={() => setShowLimitModal(false)}
        resourceType={limitModalData.resourceType}
        currentUsage={limitModalData.currentUsage}
        limit={limitModalData.limit}
        canBuyAddon={limitModalData.canBuyAddon}
        addonPrice={limitModalData.addonPrice}
      />
    </div>
  )
}
