/**
 * "Terbitkan ke subdomain" — put one of my generated drafts live, from My
 * Projects: on an address of its own, or OVER one of my live sites.
 *
 * A draft made in another session (agp: generated, reviewed, approved) had
 * no way to go live: the create page only publishes the page it holds in
 * memory. The first answer was a replace mode (POST /api/publish with
 * draft_id + replace_website_id). But replacing was then the ONLY choice, so
 * a draft for a new business (built from Claude: Maison Dahlia Couture)
 * could go live only by taking over an unrelated shop's page, and the dialog
 * pre-picked whichever live site came first (nasi-kandar-majid). Now a draft
 * goes to its own subdomain by default (draft_id + subdomain); replacing is
 * the default only when a live site carries the same business name.
 *
 * Either way the backend resolves everything from the rows server-side —
 * ownership, the draft's HTML, its menu and business fields — so the page
 * sends only ids and the address.
 *
 * Pure module (no React, no fetch) so the rules are unit-testable.
 */

import { siteHost } from './siteDomains'

export interface SiteRow {
  id: string
  business_name: string
  subdomain: string | null
  /** One of SITE_DOMAINS */
  site_domain?: string | null
  status: string
  /** A generated draft that can be published from My Projects. */
  replaceable_draft?: boolean
  /** For such a draft: the address asked for at generation, or one from its name. */
  suggested_subdomain?: string | null
}

/** 'new': the draft's own subdomain. 'replace': over one of my live sites. */
export type PublishMode = 'new' | 'replace'

/** Live sites a draft may replace: published, with a real subdomain. */
export function liveTargets(sites: SiteRow[]): SiteRow[] {
  return sites.filter(
    (s) => s.status === 'published' && !!s.subdomain && !s.subdomain.startsWith('draft-'),
  )
}

/** Whether a card gets the "Terbitkan ke subdomain" button. A draft needs no
 *  live site to replace: it can take an address of its own. */
export function canPublishToSubdomain(site: SiteRow, _sites?: SiteRow[]): boolean {
  return !!site.replaceable_draft
}

function norm(name: string): string {
  return name.trim().toLowerCase().replace(/\s+/g, ' ')
}

/** The live site that is this draft's business already, if there is one. */
export function sameBusinessTarget(draft: SiteRow, targets: SiteRow[]): SiteRow | null {
  const name = norm(draft.business_name)
  return (name && targets.find((t) => norm(t.business_name) === name)) || null
}

/** A new version of a business that is already live replaces its page; any
 *  other draft is a new site and gets its own subdomain. */
export function defaultMode(draft: SiteRow, targets: SiteRow[]): PublishMode {
  return sameBusinessTarget(draft, targets) ? 'replace' : 'new'
}

/** What the subdomain field keeps as the merchant types. */
export function cleanSubdomainInput(raw: string): string {
  return raw.toLowerCase().replace(/[^a-z0-9-]/g, '').slice(0, 63)
}

/** "Maison Dahlia Couture" -> "maison-dahlia-couture" */
export function slugFromName(name: string): string {
  return name
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40)
    .replace(/-+$/g, '')
}

/** The address first offered for a draft. */
export function suggestedSubdomain(draft: SiteRow): string {
  return cleanSubdomainInput(draft.suggested_subdomain || '').replace(/^-+|-+$/g, '') || slugFromName(draft.business_name)
}

/** The suggestion and two fallbacks, tried in order when the dialog opens. */
export function subdomainCandidates(base: string): string[] {
  return base ? [base, `${base.slice(0, 60)}-2`, `${base.slice(0, 60)}-3`] : []
}

/** Why this subdomain cannot be used as typed, or '' when the format is fine. */
export function subdomainFormatError(subdomain: string): string {
  if (subdomain.length < 2) return 'Sekurang-kurangnya 2 aksara.'
  if (!/^[a-z0-9-]+$/.test(subdomain)) return 'Huruf kecil, nombor dan tanda sempang (-) sahaja.'
  if (subdomain.startsWith('-') || subdomain.endsWith('-')) return 'Tidak boleh bermula atau berakhir dengan tanda sempang.'
  return ''
}

/** My own live site on this subdomain, if any (then the choice is to replace it). */
export function ownLiveSiteOn(subdomain: string, sites: SiteRow[]): SiteRow | null {
  return liveTargets(sites).find((s) => s.subdomain === subdomain) || null
}

/** The request body for publishing a draft to its own subdomain. */
export function newSubdomainPublishBody(draftId: string, subdomain: string): { draft_id: string; subdomain: string } {
  return { draft_id: draftId, subdomain }
}

/** What is about to happen, in the "subdomain baharu" mode. */
export function newSubdomainNote(draft: SiteRow, subdomain: string, domain?: string | null): string {
  return (
    `Draf "${draft.business_name}" akan diterbitkan sebagai laman baharu di ${siteHost(subdomain, domain)}. ` +
    'Laman anda yang lain tidak berubah.'
  )
}

/** Pre-select the live site with the same business name, else the first. */
export function defaultTarget(draft: SiteRow, targets: SiteRow[]): SiteRow | null {
  if (targets.length === 0) return null
  return targets.find((t) => norm(t.business_name) === norm(draft.business_name)) || targets[0]
}

export function targetLabel(target: SiteRow): string {
  return `${siteHost(target.subdomain || '', target.site_domain)} — ${target.business_name}`
}

/** The request body for the replace publish. */
export function replacePublishBody(draftId: string, targetId: string): { draft_id: string; replace_website_id: string } {
  return { draft_id: draftId, replace_website_id: targetId }
}

/** The warning shown before the swap. */
export function replaceWarning(draft: SiteRow, target: SiteRow): string {
  return (
    `Halaman langsung di ${siteHost(target.subdomain || '', target.site_domain)} akan digantikan dengan draf ` +
    `"${draft.business_name}". Halaman lama tidak boleh dipulihkan selepas ini.`
  )
}

/** Merchant-facing message for a refused or failed publish. */
export function replaceErrorMessage(status: number, body: { error?: string; message?: string } | null): string {
  if (body?.error === 'email_not_verified') return 'Sila sahkan e-mel anda sebelum menerbitkan.'
  if (body?.message) return body.message
  if (status === 401) return 'Sesi tamat. Sila log masuk semula.'
  return 'Gagal menerbitkan. Sila cuba lagi.'
}

/** Drafts the merchant can publish now (listed first by the API). */
export function publishableDrafts(sites: SiteRow[]): SiteRow[] {
  return sites.filter((s) => canPublishToSubdomain(s, sites))
}

/** The query that opens the publish dialog on My Projects. */
export function publishLink(draftId: string): string {
  return `/my-projects?publish=${encodeURIComponent(draftId)}`
}

/** The draft named by ?publish=<id>, when it can be published. */
export function draftFromQuery(search: string, sites: SiteRow[]): SiteRow | null {
  const id = new URLSearchParams(search).get('publish')
  if (!id) return null
  const draft = sites.find((s) => s.id === id)
  return draft && canPublishToSubdomain(draft, sites) ? draft : null
}
