'use client';

import { siteHost } from '@/lib/siteDomains'
import { useState, useEffect, useMemo, useRef } from 'react';
import { useRouter, useParams } from 'next/navigation';
import toast from 'react-hot-toast';
import { Modal, confirmDialog } from '@/components/ui/popups';
import {
  supabase,
  getCurrentUser,
  getStoredToken,
  getApiAuthToken,
} from '@/lib/supabase';
import { buildRegenerateWarning } from '@/lib/regenerateWarning';
import {
  STYLE_CHIPS,
  applyStyleChip,
  chipIsStillApplied,
  type StyleChipId,
} from '@/lib/regenerateStyleChips';
import {
  detectIntent,
  detectWhatsappNumberChange,
  type IntentResult,
} from '@/lib/aiAssistantIntent';
import { pollMessageForElapsed } from '@/lib/regeneratePollMessages';
import { DESIGN_BRIEF_MAX, normalizeDesignBrief } from '@/lib/designBrief';
import { tidySpokenInstruction, voiceEditRoute, voiceMessage } from '@/lib/voiceStory';
import VoiceEditButton from '@/components/VoiceEditButton';
import DesignStudioPanel from '@/components/DesignStudioPanel';
import HeroVideoPanel from '@/components/HeroVideoPanel';
import PromoKitPanel from '@/components/PromoKitPanel';
import VersionHistoryPanel from '@/components/VersionHistoryPanel';

// Backend API URL
const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'https://binaapp-backend.onrender.com';

// Prefill suggestions under the prompt box. The first two route to a
// quick edit, the last two to a full regenerate — a deliberate mix so
// the user sees both kinds of outcome.
const QUICK_SUGGESTIONS = [
  'Tukar warna jadi merah',
  'Tambah nombor telefon',
  'Buat lagi modern',
  'Dark theme',
] as const;

interface Website {
  id: string;
  name?: string;
  business_name?: string;
  subdomain: string | null;
  html_content: string | null;
  user_id: string;
  description?: string | null;
  generation_count?: number | null;
  status?: string;
  whatsapp_number?: string | null;
}

function mapQuickEditError(code?: string): string {
  switch (code) {
    case 'Timeout - cuba lagi':
      return 'Timeout - cuba lagi dalam beberapa saat.';
    case 'No API key':
      return 'AI tidak dikonfigurasi. Sila hubungi sokongan.';
    case 'Missing data':
      return 'Data tidak lengkap. Cuba lagi.';
    case 'Unauthorized':
      return 'Sila log masuk semula.';
    case 'Edit not applied':
      return 'AI tidak dapat buat perubahan ini. Halaman anda tidak berubah. Cuba ayat yang lebih khusus.';
    case 'Page incomplete':
      return 'Halaman ini tidak lengkap. Pulihkan versi terdahulu di Sejarah Versi.';
    case 'Page too long':
      return 'Halaman ini terlalu panjang untuk diubah oleh AI.';
    default:
      return 'Gagal. Cuba lagi.';
  }
}

export default function EditorPage() {
  const params = useParams();
  const id = params.id as string;
  const router = useRouter();

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [website, setWebsite] = useState<Website | null>(null);
  const [html, setHtml] = useState('');
  const [error, setError] = useState<string | null>(null);

  // Unified AI Assistant state. `prompt` is the single source of truth
  // for everything the user wants to do — `detectIntent` decides whether
  // it's a quick edit or a full regenerate.
  const [prompt, setPrompt] = useState('');
  // Senior Designer mode: optional design direction sent with a full
  // regenerate ("buat lagi gelap, aksen emas"). Never persisted — it
  // applies to that one regeneration.
  const [designBrief, setDesignBrief] = useState('');
  const [applying, setApplying] = useState(false);
  const [assistantMode, setAssistantMode] = useState<
    'quick_edit' | 'full_regenerate' | null
  >(null);
  const [assistantError, setAssistantError] = useState<string | null>(null);
  const [pollText, setPollText] = useState('');

  // Full-regenerate confirm modal (photo-replacement warning). Only the
  // full_regenerate path opens it — quick edits run immediately.
  const [showRegenerateConfirm, setShowRegenerateConfirm] = useState(false);
  const [uploadedImageCount, setUploadedImageCount] = useState(0);
  const [acknowledgeReplace, setAcknowledgeReplace] = useState(false);

  // Selected style hint chip (single-select; composes the prompt text).
  const [selectedChipId, setSelectedChipId] = useState<StyleChipId | null>(null);

  // True when a quick edit changed the in-memory html but it hasn't been
  // saved yet. Drives the unsaved-changes guard. A full regenerate is
  // persisted server-side, so it does NOT set this flag.
  const [dirty, setDirty] = useState(false);

  // "Cakap untuk ubah": the last sentence the speech model heard, shown
  // back so the merchant can see what the AI acted on.
  const [heard, setHeard] = useState<string | null>(null);
  // The page before and after the last quick edit. The undo button shows
  // only while the buffer still holds that edit's result.
  const [lastEdit, setLastEdit] = useState<{ before: string; after: string } | null>(null);

  // On a phone or tablet the preview sits below every panel. A button in
  // the bottom bar jumps to it, then back to where the merchant was.
  const [previewInView, setPreviewInView] = useState(false);
  const returnScrollRef = useRef<number | null>(null);

  // Poll bookkeeping kept in refs so the unmount cleanup can clear the
  // interval and the elapsed-time message stays stable across renders.
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollStartRef = useRef<number>(0);
  const pollErrorsRef = useRef<number>(0);

  const detected: IntentResult | null = useMemo(() => {
    const t = prompt.trim();
    return t.length > 0 ? detectIntent(t) : null;
  }, [prompt]);

  function stopPolling() {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }

  useEffect(() => {
    loadWebsite();
    loadUploadedImageCount();
  }, [id]);

  // Memory-leak fix: clear any running poll interval when the component
  // unmounts. Without this, navigating away mid-regenerate left the
  // 3s interval running and calling setState on an unmounted component.
  useEffect(() => {
    return () => stopPolling();
  }, []);

  // Track whether the preview is on screen, so the jump button can offer
  // the way back instead. The preview only exists once loading is done.
  useEffect(() => {
    if (loading || error) return;
    const el = document.getElementById('editor-preview');
    if (!el || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(
      ([entry]) => setPreviewInView(entry.isIntersecting && entry.intersectionRatio >= 0.5),
      { threshold: [0, 0.5, 1] }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [loading, error]);

  // Warn before leaving (tab close / refresh) when there are unsaved
  // quick-edit changes. Browsers show their own generic prompt here.
  useEffect(() => {
    if (!dirty) return;
    const handler = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [dirty]);

  async function loadUploadedImageCount() {
    try {
      const url = `${API_BASE}/api/v1/websites/${id}/menu-items`;
      const customToken = getStoredToken();
      const headers: Record<string, string> = {};
      if (customToken) headers['Authorization'] = `Bearer ${customToken}`;
      const resp = await fetch(url, { headers });
      if (!resp.ok) return;
      const items = await resp.json();
      if (!Array.isArray(items)) return;
      const count = items.filter(
        (it: { image_url?: string | null }) =>
          typeof it?.image_url === 'string' && it.image_url.trim().length > 0
      ).length;
      setUploadedImageCount(count);
    } catch (err) {
      console.warn('Failed to fetch uploaded image count:', err);
    }
  }

  async function loadWebsite() {
    try {
      setLoading(true);

      const customToken = getStoredToken();
      const customUser = await getCurrentUser();

      if (customToken && customUser) {
        const response = await fetch(`${API_BASE}/api/v1/websites/${id}`, {
          headers: {
            Authorization: `Bearer ${customToken}`,
            'Content-Type': 'application/json',
          },
        });

        if (response.status === 401) {
          router.push('/login');
          return;
        }

        if (response.ok) {
          const data = await response.json();
          setWebsite(data);
          setHtml(data.html_content || '');
        } else {
          setError('Website tidak dijumpai');
          setTimeout(() => router.push('/dashboard'), 2000);
        }
        return;
      }

      // Fallback to Supabase session
      if (!supabase) {
        setError('Sila log masuk');
        router.push('/login');
        return;
      }

      const {
        data: { session },
      } = await supabase.auth.getSession();
      if (!session) {
        router.push('/login');
        return;
      }

      const { data, error } = await supabase
        .from('websites')
        .select('*')
        .eq('id', id)
        .eq('user_id', session.user.id)
        .single();

      if (error || !data) {
        setError('Website tidak dijumpai');
        setTimeout(() => router.push('/dashboard'), 2000);
        return;
      }

      setWebsite(data);
      setHtml(data.html_content || '');
    } catch (e) {
      console.error('Error loading website:', e);
      setError('Ralat memuatkan website');
    } finally {
      setLoading(false);
    }
  }

  async function saveWebsite() {
    if (!website) return;

    setSaving(true);
    try {
      const customToken = getStoredToken();

      if (customToken) {
        const response = await fetch(`${API_BASE}/api/v1/websites/${id}`, {
          method: 'PUT',
          headers: {
            Authorization: `Bearer ${customToken}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ html_content: html }),
        });

        if (response.ok) {
          setDirty(false);
          toast.success('✓ Tersimpan', { duration: 2000 });
          return;
        } else if (response.status === 401) {
          router.push('/login');
          return;
        } else if (response.status === 422) {
          // The backend refused a cut-off page; the live site is unchanged.
          const data = await response.json().catch(() => ({}));
          toast.error(
            data?.detail?.message || 'Halaman ini tidak lengkap, jadi ia tidak disimpan.',
            { duration: 8000 }
          );
          return;
        } else {
          throw new Error('Failed to save via API');
        }
      }

      // Fallback to Supabase for legacy users
      if (!supabase) {
        toast.error('Sila log masuk semula.');
        router.push('/login');
        return;
      }

      const { error } = await supabase
        .from('websites')
        .update({
          html_content: html,
          updated_at: new Date().toISOString(),
        })
        .eq('id', id);

      if (error) throw error;

      if (website.subdomain) {
        try {
          const blob = new Blob([html], { type: 'text/html' });
          const { error: storageError } = await supabase.storage
            .from('websites')
            .upload(`${website.subdomain}/index.html`, blob, {
              upsert: true,
              contentType: 'text/html',
            });
          if (storageError) {
            console.error('Storage update error:', storageError);
          }
        } catch (storageErr) {
          console.error('Storage error:', storageErr);
        }
      }

      setDirty(false);
      toast.success('✓ Tersimpan', { duration: 2000 });
    } catch (e) {
      console.error('Error saving:', e);
      toast.error('Ralat menyimpan. Sila cuba lagi.');
    } finally {
      setSaving(false);
    }
  }

  // Entry point for the single "Laksanakan" button. Routes to the right
  // backend based on detected intent.
  function applyChanges() {
    if (!website || applying) return;
    setAssistantError(null);
    // A WhatsApp-number change is a contact-field edit — it must NEVER route
    // through the credit-gated regenerate. Intercept it and use the dedicated
    // credit-free contact-update endpoint (updates the DB field + wa.me links).
    const newWhatsapp = detectWhatsappNumberChange(prompt);
    if (newWhatsapp) {
      runContactUpdate(newWhatsapp);
      return;
    }
    const result = detectIntent(prompt);
    if (result.intent === 'quick_edit') {
      runQuickEdit();
    } else {
      setAcknowledgeReplace(false);
      setShowRegenerateConfirm(true);
    }
  }

  // Credit-free contact update: PATCH /api/v1/websites/{id}/contact. Persists
  // the new WhatsApp number to the DB field and rewrites wa.me links in the
  // stored HTML server-side, then republishes. No AI, no credit consumed.
  async function runContactUpdate(newWhatsapp: string) {
    if (!website) return;
    const token = await getApiAuthToken();
    if (!token) {
      const msg = 'Sila log masuk semula untuk meneruskan.';
      setAssistantError(msg);
      toast.error(msg);
      return;
    }

    setApplying(true);
    setAssistantMode('quick_edit');
    try {
      const response = await fetch(
        `${API_BASE}/api/v1/websites/${id}/contact`,
        {
          method: 'PATCH',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({ whatsapp_number: newWhatsapp }),
        }
      );

      if (response.status === 401) {
        router.push('/login');
        return;
      }

      const data = await response.json().catch(() => ({}));
      if (response.ok && data?.success) {
        if (typeof data.html_content === 'string' && data.html_content) {
          setHtml(data.html_content);
        }
        setWebsite((prev) =>
          prev ? { ...prev, whatsapp_number: data.whatsapp_number } : prev
        );
        // Server already persisted + republished — buffer is in sync.
        setDirty(false);
        setPrompt('');
        setSelectedChipId(null);
        toast.success('Nombor WhatsApp dikemas kini.');
      } else {
        const detail = (data as { detail?: unknown })?.detail;
        let msg = 'Ralat mengemas kini nombor WhatsApp. Sila cuba lagi.';
        if (typeof detail === 'string') msg = detail;
        else if (detail && typeof detail === 'object' && 'message' in detail) {
          msg = String((detail as { message?: unknown }).message ?? msg);
        }
        setAssistantError(msg);
        toast.error(msg);
      }
    } catch (e) {
      console.error('Contact update error:', e);
      const msg = 'Ralat rangkaian. Cuba lagi.';
      setAssistantError(msg);
      toast.error(msg);
    } finally {
      setApplying(false);
      setAssistantMode(null);
    }
  }

  // Quick edit: POST /api/edit-website (proxies to /api/edit-html) WITH
  // an auth token. Updates the in-memory html only — not persisted until
  // the user hits Simpan, so we mark the buffer dirty.
  async function runQuickEdit(spoken?: string) {
    const token = await getApiAuthToken();
    if (!token) {
      const msg = 'Sila log masuk semula untuk meneruskan.';
      setAssistantError(msg);
      toast.error(msg);
      return;
    }

    setApplying(true);
    setAssistantMode('quick_edit');
    const instruction = (spoken ?? prompt).trim();
    try {
      const response = await fetch('/api/edit-website', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        // website_id lets the backend verify sensitive claims in the edit
        // result against this site's stored business data (edit guards).
        body: JSON.stringify({ html, instruction, website_id: id }),
      });

      if (response.status === 401) {
        router.push('/login');
        return;
      }

      const data = await response.json().catch(() => ({}));
      if (response.ok && data?.success && data?.html) {
        setLastEdit({ before: html, after: data.html });
        setHtml(data.html);
        setDirty(true);
        // On a phone the preview sits below the assistant: after a spoken
        // edit, bring it into view so the change is seen without scrolling.
        if (spoken) {
          setTimeout(showPreview, 150);
        }
        setPrompt('');
        setSelectedChipId(null);
        toast.success('Perubahan dibuat. Tekan Simpan untuk kekal.');
      } else {
        const msg = mapQuickEditError(data?.error);
        setAssistantError(msg);
        toast.error(msg);
      }
    } catch (e) {
      console.error('Quick edit error:', e);
      const msg = 'Ralat rangkaian. Cuba lagi.';
      setAssistantError(msg);
      toast.error(msg);
    } finally {
      setApplying(false);
      setAssistantMode(null);
    }
  }

  // "Cakap untuk ubah". The spoken sentence always lands in the prompt box.
  // Only a small, specific edit runs by itself (it is not stored until
  // Simpan and can be undone); a full regenerate or a WhatsApp change
  // waits for the merchant to read the sentence and press the button.
  function handleSpoken(spokenRaw: string) {
    const spoken = tidySpokenInstruction(spokenRaw).slice(0, 5000);
    if (!spoken || !website || applying) return;
    setAssistantError(null);
    setHeard(spoken);
    setPrompt(spoken);
    setSelectedChipId(null);
    const route = voiceEditRoute(spoken);
    if (route === 'apply') {
      runQuickEdit(spoken);
      return;
    }
    toast(
      voiceMessage('ms', route === 'confirm_contact' ? 'editConfirmContact' : 'editConfirmBig'),
      { id: 'voice-story', icon: '👀', duration: 6000 }
    );
  }

  function scrollBehavior(): ScrollBehavior {
    return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
  }

  // Remembers where the merchant was, then brings the preview into view.
  function showPreview() {
    returnScrollRef.current = window.scrollY;
    document
      .getElementById('editor-preview')
      ?.scrollIntoView({ behavior: scrollBehavior(), block: 'start' });
  }

  // Bottom-bar button: to the preview, or back to the controls from it.
  function togglePreview() {
    if (previewInView) {
      window.scrollTo({ top: returnScrollRef.current ?? 0, behavior: scrollBehavior() });
      returnScrollRef.current = null;
      return;
    }
    showPreview();
  }

  function undoLastEdit() {
    if (!lastEdit || applying || html !== lastEdit.after) return;
    setHtml(lastEdit.before);
    // The buffer may now differ from what is stored (the edit could have
    // been saved in between), so it is treated as unsaved.
    setDirty(true);
    setLastEdit(null);
    toast.success(voiceMessage('ms', 'editUndone'));
  }

  // Full regenerate: PATCH /regenerate then poll GET /:id until status
  // leaves 'generating'. The job is persisted server-side, so this does
  // NOT mark the buffer dirty.
  async function runRegenerate() {
    if (!website) return;
    setAssistantError(null);

    const token = await getApiAuthToken();
    if (!token) {
      const msg = 'Sila log masuk semula untuk meneruskan.';
      setAssistantError(msg);
      toast.error(msg);
      return;
    }

    setApplying(true);
    setAssistantMode('full_regenerate');
    pollStartRef.current = Date.now();
    pollErrorsRef.current = 0;
    setPollText(pollMessageForElapsed(0));

    try {
      const body: Record<string, string> = {};
      const trimmed = prompt.trim();
      if (trimmed.length > 0) body.description = trimmed;
      const brief = normalizeDesignBrief(designBrief);
      if (brief) body.design_brief = brief;

      const response = await fetch(
        `${API_BASE}/api/v1/websites/${id}/regenerate`,
        {
          method: 'PATCH',
          headers: {
            Authorization: `Bearer ${token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify(body),
        }
      );

      if (response.status === 401) {
        router.push('/login');
        return;
      }

      if (!response.ok) {
        const errBody = await response.json().catch(() => ({}));
        const detail = errBody?.detail;
        let msg = 'Ralat regenerate. Sila cuba lagi.';
        if (typeof detail === 'string') msg = detail;
        else if (detail?.message) msg = detail.message;
        setAssistantError(msg);
        toast.error(msg);
        setApplying(false);
        setAssistantMode(null);
        return;
      }

      // Poll until the background AI task finishes. Cap at ~5min so a
      // stuck job doesn't loop forever. Interval id is stored in a ref
      // so unmount can cancel it.
      const maxAttempts = 100; // 100 * 3s = 5 minutes
      let attempt = 0;
      stopPolling();
      pollRef.current = setInterval(async () => {
        attempt += 1;
        setPollText(pollMessageForElapsed(Date.now() - pollStartRef.current));

        if (attempt > maxAttempts) {
          stopPolling();
          setApplying(false);
          setAssistantMode(null);
          const msg =
            'Regenerate mengambil masa terlalu lama. Sila refresh halaman.';
          setAssistantError(msg);
          toast.error(msg);
          return;
        }

        try {
          const statusResp = await fetch(`${API_BASE}/api/v1/websites/${id}`, {
            headers: { Authorization: `Bearer ${token}` },
          });

          if (!statusResp.ok) {
            // Tolerate a few transient blips, then give up so the
            // button isn't stranded in the "applying" state forever.
            pollErrorsRef.current += 1;
            if (pollErrorsRef.current >= 3) {
              stopPolling();
              setApplying(false);
              setAssistantMode(null);
              const msg = 'Gagal menyemak status. Sila cuba lagi.';
              setAssistantError(msg);
              toast.error(msg);
            }
            return;
          }

          pollErrorsRef.current = 0;
          const data = await statusResp.json();
          if (data.status === 'generating') return;

          stopPolling();
          setWebsite(data);
          setHtml(data.html_content || '');
          setPrompt('');
          setSelectedChipId(null);
          setApplying(false);
          setAssistantMode(null);

          if (data.status === 'failed') {
            const msg =
              'Regenerate gagal. AI tidak dapat menjana laman web. Sila cuba lagi.';
            setAssistantError(msg);
            toast.error(msg);
          } else {
            toast.success('Website baru siap. Tekan Simpan untuk kekal.');
          }
        } catch (pollErr) {
          console.warn('Poll error:', pollErr);
          pollErrorsRef.current += 1;
          if (pollErrorsRef.current >= 3) {
            stopPolling();
            setApplying(false);
            setAssistantMode(null);
            const msg = 'Ralat rangkaian semasa menyemak status. Sila cuba lagi.';
            setAssistantError(msg);
            toast.error(msg);
          }
        }
      }, 3000);
    } catch (e) {
      console.error('Regenerate error:', e);
      stopPolling();
      const msg = 'Ralat regenerate. Sila cuba lagi.';
      setAssistantError(msg);
      toast.error(msg);
      setApplying(false);
      setAssistantMode(null);
    }
  }

  async function handleBack() {
    if (dirty) {
      const leave = await confirmDialog({
        title: 'Tinggal halaman?',
        message: 'Anda ada perubahan tidak disimpan. Tinggal halaman?',
        confirmText: 'Tinggal halaman',
        cancelText: 'Kekal di sini',
        variant: 'danger',
      });
      if (!leave) return;
    }
    router.push('/dashboard');
  }

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gray-50">
        <div className="text-center">
          <div className="animate-spin h-12 w-12 border-4 border-indigo-500 border-t-transparent rounded-full mx-auto mb-4"></div>
          <p className="text-gray-600">Memuatkan editor...</p>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gray-50">
        <div className="text-center">
          <div className="text-6xl mb-4">⚠️</div>
          <h1 className="text-2xl font-bold text-gray-800 mb-2">{error}</h1>
          <p className="text-gray-500 mb-4">Mengalihkan ke senarai projek...</p>
        </div>
      </div>
    );
  }

  const applyDisabled =
    applying || (!prompt.trim() && !website?.description);

  return (
    <div className="min-h-screen flex flex-col bg-gradient-to-b from-indigo-50/40 to-gray-50">
      {/* Header */}
      <header className="sticky top-0 z-30 bg-white/90 backdrop-blur border-b border-gray-200">
        <div className="max-w-6xl mx-auto px-4 py-3 flex items-center justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-base sm:text-lg font-bold text-gray-900 truncate">
              {website?.business_name || website?.name || 'Editor'}
            </h1>
            {website?.subdomain && (
              <p className="text-xs text-gray-500 truncate">
                {siteHost(website.subdomain, (website as { site_domain?: string | null }).site_domain)}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={handleBack}
              className="px-3 sm:px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-50 transition-colors"
            >
              ← Kembali
            </button>
            <button
              type="button"
              onClick={togglePreview}
              data-testid="preview-jump-header"
              className="hidden sm:inline-flex lg:hidden items-center px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-50 transition-colors"
            >
              {previewInView ? '✏️ Sambung ubah' : '👁 Pratonton'}
            </button>
            <button
              onClick={saveWebsite}
              disabled={saving}
              className="hidden sm:inline-flex items-center gap-1.5 px-4 py-2 bg-indigo-600 text-white rounded-lg text-sm font-semibold hover:bg-indigo-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {saving ? 'Menyimpan…' : 'Simpan'}
              {dirty && !saving && (
                <span
                  className="h-2 w-2 rounded-full bg-amber-300"
                  aria-label="Perubahan belum disimpan"
                />
              )}
            </button>
          </div>
        </div>
      </header>

      {/* Body */}
      <main className="flex-1 w-full max-w-6xl mx-auto px-4 py-5 pb-24 sm:pb-6">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          {/* Left column: the two ways to change the site — AI (costs a
              generation) and Design Studio (free). They stack; the preview
              stays sticky in its own column. */}
          <div className="flex flex-col gap-5">
          {/* AI Assistant — the hero of the page */}
          <section className="bg-white border border-indigo-100 rounded-2xl p-5 sm:p-6 shadow-sm ring-1 ring-indigo-50">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-2xl">🪄</span>
              <h2 className="text-lg font-bold text-gray-900">AI Assistant</h2>
            </div>
            <p className="text-sm text-gray-500 mb-4">
              Taip atau cakap apa-apa perubahan — AI akan tentukan sama ada edit kecil
              atau jana semula keseluruhan laman web.
              {typeof website?.generation_count === 'number' && (
                <span className="ml-1 text-gray-400">
                  (sudah regenerate {Math.max(0, website.generation_count - 1)}x)
                </span>
              )}
            </p>

            <div className="mb-4 rounded-xl border border-gray-200 bg-gray-50 p-3">
              <VoiceEditButton
                busy={applying}
                getToken={async () => (await getApiAuthToken()) || getStoredToken()}
                onText={handleSpoken}
              />
              {heard && (
                <p className="mt-2 text-xs text-gray-600" data-testid="voice-heard">
                  <span className="font-semibold">{voiceMessage('ms', 'editHeard')}</span>{' '}
                  &ldquo;{heard}&rdquo;
                </p>
              )}
            </div>

            {/* Current stored description */}
            {website?.description && (
              <div className="bg-gray-50 border border-gray-200 rounded-lg p-3 mb-4">
                <div className="text-[11px] font-semibold text-gray-500 uppercase tracking-wide mb-1">
                  Penerangan semasa
                </div>
                <p className="text-sm text-gray-700 whitespace-pre-wrap">
                  {website.description}
                </p>
              </div>
            )}

            {/* Style chips */}
            <label className="block text-xs font-semibold text-gray-700 mb-1.5">
              Pilih gaya (pilihan)
            </label>
            <StyleChipRow
              chips={STYLE_CHIPS}
              selectedChipId={selectedChipId}
              disabled={applying}
              onSelect={(nextId) => {
                const effectivePrev = chipIsStillApplied(prompt, selectedChipId)
                  ? selectedChipId
                  : null;
                const finalNext = nextId === selectedChipId ? null : nextId;
                setPrompt((current) =>
                  applyStyleChip(current, effectivePrev, finalNext)
                );
                setSelectedChipId(finalNext);
              }}
            />

            {/* Single prompt input */}
            <label
              htmlFor="ai-prompt"
              className="block text-xs font-semibold text-gray-700 mb-1.5 mt-4"
            >
              Apa anda nak ubah?
            </label>
            <textarea
              id="ai-prompt"
              value={prompt}
              data-testid="ai-assistant-prompt"
              onChange={(e) => {
                const next = e.target.value;
                setPrompt(next);
                if (selectedChipId && !chipIsStillApplied(next, selectedChipId)) {
                  setSelectedChipId(null);
                }
              }}
              disabled={applying}
              rows={3}
              maxLength={5000}
              placeholder={
                website?.description
                  ? 'Cth: "Tukar warna button jadi merah" atau "Buat lagi modern" (kosongkan untuk jana semula penerangan asal)'
                  : 'Cth: "Tukar warna button jadi merah" atau "Buat lagi modern"'
              }
              className="w-full border border-gray-300 rounded-lg p-3 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:bg-gray-50 disabled:cursor-not-allowed resize-vertical"
            />

            {/* Senior Designer brief — only meaningful for a full regenerate,
                where the AI designer reads it as the top design priority. */}
            {(!detected || detected.intent === 'full_regenerate') && (
              <div className="mt-3">
                <label
                  htmlFor="ai-design-brief"
                  className="block text-xs font-semibold text-gray-600 mb-1"
                >
                  🎨 Arahan design untuk jana semula (pilihan)
                </label>
                <textarea
                  id="ai-design-brief"
                  data-testid="ai-design-brief"
                  value={designBrief}
                  onChange={(e) => setDesignBrief(e.target.value.slice(0, DESIGN_BRIEF_MAX))}
                  disabled={applying}
                  rows={2}
                  maxLength={DESIGN_BRIEF_MAX}
                  placeholder='Cth: "Gelap dan mewah, satu aksen emas, heading serif besar, menu sebagai senarai"'
                  className="w-full border border-gray-200 rounded-lg p-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:bg-gray-50 disabled:cursor-not-allowed resize-vertical"
                />
                <p className="text-[11px] text-gray-400 mt-1">
                  Designer AI ikut arahan ni dulu, kemudian reka concept sendiri. Fakta bisnes tak berubah.
                </p>
              </div>
            )}

            {/* Quick suggestions */}
            <div className="mt-3 flex flex-wrap gap-2">
              {QUICK_SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  type="button"
                  disabled={applying}
                  onClick={() => {
                    setPrompt(s);
                    setSelectedChipId(null);
                  }}
                  className="text-xs bg-gray-100 text-gray-700 px-3 py-1.5 rounded-full hover:bg-gray-200 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {s}
                </button>
              ))}
            </div>

            {/* Detected intent badge */}
            {detected && (
              <div
                className="mt-4 flex items-start gap-2"
                data-testid="detected-intent"
                data-intent={detected.intent}
              >
                <span
                  className={[
                    'shrink-0 inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-1 rounded-full',
                    detected.intent === 'quick_edit'
                      ? 'bg-emerald-100 text-emerald-700'
                      : 'bg-indigo-100 text-indigo-700',
                  ].join(' ')}
                  title={
                    detected.indicators.length
                      ? `${detected.reason} (${detected.indicators.join(', ')})`
                      : detected.reason
                  }
                >
                  {detected.intent === 'quick_edit'
                    ? '🔧 Edit pantas'
                    : '🎨 Jana semula penuh'}
                </span>
                <span className="text-xs text-gray-500 leading-relaxed">
                  {detected.reason}
                </span>
              </div>
            )}

            {assistantError && (
              <div className="mt-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg p-3">
                {assistantError}
              </div>
            )}

            {/* Apply button */}
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <button
                type="button"
                data-testid="apply-changes"
                onClick={applyChanges}
                disabled={applyDisabled}
                className="px-5 py-2.5 bg-indigo-600 text-white rounded-lg text-sm font-semibold hover:bg-indigo-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {applying ? '⏳ Memproses…' : '🪄 Laksanakan Perubahan'}
              </button>
              {applying && assistantMode === 'full_regenerate' && (
                <span className="text-xs text-gray-500">
                  {pollText || 'Menjana laman web baru...'}
                </span>
              )}
              {applying && assistantMode === 'quick_edit' && (
                <span className="text-xs text-gray-500">
                  AI sedang membuat perubahan…
                </span>
              )}
            </div>
          </section>

          {/* Design Studio — credit-free recolour / typography.
              Deliberately a SEPARATE surface from the AI assistant above:
              a colour change here costs nothing and cannot move the copy,
              which is the opposite of what a regenerate does. It writes
              straight through to the stored site, so the local buffer is
              refreshed and left clean rather than marked dirty. */}
          <DesignStudioPanel
            websiteId={id}
            isPublished={!!website?.subdomain}
            onHtmlChange={(next) => {
              setHtml(next);
              setDirty(false);
            }}
          />

          {/* Hero Video Background — a GLM-generated clip behind the hero.
              Generating the clip is the one AI call; applying, adjusting
              and removing it are credit-free HTML patches, so like the
              Design Studio it writes straight through to the stored site
              and leaves the local buffer clean. Renders nothing while the
              server-side flag (HERO_VIDEO_ENABLED) is off. */}
          <HeroVideoPanel
            websiteId={id}
            onHtmlChange={(next) => {
              setHtml(next);
              setDirty(false);
            }}
          />

          {/* Sejarah Versi — earlier copies of the page, restorable for
              free. A restore writes straight through to the stored (and
              live) site, so the buffer is refreshed and left clean. The
              list reloads whenever the page's HTML changes underneath it
              (a save, a regenerate, a theme change). */}
          <VersionHistoryPanel
            websiteId={id}
            hasUnsavedChanges={dirty}
            refreshKey={`${saving}:${applying}:${dirty ? '' : html.length}`}
            onHtmlChange={(next) => {
              setHtml(next);
              setDirty(false);
            }}
          />

          {/* Promo Kit — share card, story poster, vCard QR, Wi-Fi QR.
              All rendered offline from the published site; nothing here
              touches the stored HTML, so no onHtmlChange is needed. */}
          <PromoKitPanel
            websiteId={id}
            isPublished={!!website?.subdomain}
            subdomain={website?.subdomain}
          />
          </div>

          {/* Live preview */}
          <section id="editor-preview" className="lg:sticky lg:top-20 self-start w-full scroll-mt-20">
            <div className="flex flex-col border border-gray-200 rounded-2xl overflow-hidden shadow-sm bg-white">
              <div className="bg-gray-100 px-4 py-2 border-b border-gray-200 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-gray-700">
                  👁 Pratonton
                </h2>
                {!applying && lastEdit && html === lastEdit.after && (
                  <button
                    type="button"
                    data-testid="undo-last-edit"
                    onClick={undoLastEdit}
                    className="px-3 py-1.5 border border-gray-300 bg-white rounded-lg text-xs font-semibold text-gray-700 hover:bg-gray-50 transition-colors"
                  >
                    ↩ {voiceMessage('ms', 'editUndo')}
                  </button>
                )}
                {dirty && (
                  <span className="text-[11px] font-medium text-amber-600">
                    Belum disimpan
                  </span>
                )}
              </div>
              <iframe
                srcDoc={html}
                className="w-full h-[55vh] lg:h-[calc(100vh-9rem)] border-0 bg-white"
                title="Website Preview"
                sandbox="allow-scripts allow-same-origin allow-forms"
              />
            </div>
          </section>
        </div>
      </main>

      {/* Mobile sticky bar: jump to the preview, and save. The support-chat
          button is lifted clear of it in globals.css (data-editor-savebar). */}
      <div
        data-editor-savebar
        className="sm:hidden fixed bottom-0 inset-x-0 z-30 flex items-stretch gap-2 bg-white border-t border-gray-200 px-4 pt-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))]"
      >
        <button
          type="button"
          onClick={togglePreview}
          data-testid="preview-jump"
          className="shrink-0 inline-flex items-center justify-center px-4 py-3 border border-gray-300 bg-white text-gray-800 rounded-lg text-sm font-semibold hover:bg-gray-50 transition-colors"
        >
          {previewInView ? '✏️ Sambung ubah' : '👁 Pratonton'}
        </button>
        <button
          onClick={saveWebsite}
          disabled={saving}
          className="flex-1 inline-flex items-center justify-center gap-1.5 px-4 py-3 bg-indigo-600 text-white rounded-lg text-sm font-semibold hover:bg-indigo-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {saving ? 'Menyimpan…' : 'Simpan'}
          {dirty && !saving && (
            <span className="h-2 w-2 rounded-full bg-amber-300" />
          )}
        </button>
      </div>

      {/* Full-regenerate confirm modal */}
      {showRegenerateConfirm && (
        <RegenerateConfirmModal
          uploadedImageCount={uploadedImageCount}
          acknowledgeReplace={acknowledgeReplace}
          onAcknowledgeChange={setAcknowledgeReplace}
          onCancel={() => setShowRegenerateConfirm(false)}
          onConfirm={() => {
            setShowRegenerateConfirm(false);
            runRegenerate();
          }}
        />
      )}
    </div>
  );
}

interface StyleChipRowProps {
  chips: readonly {
    id: StyleChipId;
    icon: string;
    label: string;
  }[];
  selectedChipId: StyleChipId | null;
  disabled: boolean;
  onSelect: (chipId: StyleChipId) => void;
}

/**
 * Horizontal row of style hint chips above the prompt box. Single-select
 * (radio behaviour). Tapping the active chip clears it. On mobile the row
 * scrolls horizontally; on desktop it wraps.
 */
function StyleChipRow({
  chips,
  selectedChipId,
  disabled,
  onSelect,
}: StyleChipRowProps) {
  return (
    <div
      role="radiogroup"
      aria-label="Gaya regenerate"
      className="flex flex-nowrap md:flex-wrap items-center gap-2 mb-1 overflow-x-auto md:overflow-visible -mx-1 px-1 pb-1"
    >
      {chips.map((chip) => {
        const active = chip.id === selectedChipId;
        return (
          <button
            key={chip.id}
            type="button"
            role="radio"
            aria-checked={active}
            aria-pressed={active}
            aria-label={chip.label}
            data-testid={`style-chip-${chip.id}`}
            data-active={active ? 'true' : 'false'}
            disabled={disabled}
            onClick={() => onSelect(chip.id)}
            className={[
              'shrink-0 inline-flex items-center gap-1 h-8 px-3 rounded-full',
              'text-xs font-medium whitespace-nowrap transition-colors',
              'focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-1',
              'disabled:opacity-50 disabled:cursor-not-allowed',
              active
                ? 'bg-indigo-600 text-white border border-indigo-600 hover:bg-indigo-700'
                : 'bg-white text-gray-700 border border-gray-300 hover:bg-gray-50',
            ].join(' ')}
          >
            <span aria-hidden="true">{chip.icon}</span>
            <span>{chip.label}</span>
            {active && (
              <span aria-hidden="true" className="ml-0.5">
                ✓
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

interface RegenerateConfirmModalProps {
  uploadedImageCount: number;
  acknowledgeReplace: boolean;
  onAcknowledgeChange: (next: boolean) => void;
  onCancel: () => void;
  onConfirm: () => void;
}

function RegenerateConfirmModal({
  uploadedImageCount,
  acknowledgeReplace,
  onAcknowledgeChange,
  onCancel,
  onConfirm,
}: RegenerateConfirmModalProps) {
  const warning = useMemo(
    () => buildRegenerateWarning(uploadedImageCount),
    [uploadedImageCount]
  );
  const confirmDisabled = warning.requiresAcknowledge && !acknowledgeReplace;
  const disabledReason = confirmDisabled
    ? 'Tick the acknowledgement checkbox to enable this button.'
    : '';

  return (
    <Modal
      open
      onClose={onCancel}
      title={warning.headline}
      hideClose
      footer={
        <>
          <button
            onClick={onCancel}
            className="inline-flex h-11 items-center justify-center rounded-xl bg-white/[0.06] px-4 text-sm font-semibold text-ink-100 ring-1 ring-white/[0.08] transition-colors hover:bg-white/[0.1] sm:h-10"
          >
            Batal
          </button>
          <button
            onClick={onConfirm}
            disabled={confirmDisabled}
            aria-disabled={confirmDisabled}
            aria-describedby={
              confirmDisabled ? 'regenerate-confirm-help' : undefined
            }
            className="inline-flex h-11 items-center justify-center rounded-xl bg-err-500 px-4 text-sm font-semibold text-white transition-colors hover:bg-err-400 disabled:cursor-not-allowed disabled:opacity-50 sm:h-10"
          >
            Ya, regenerate
          </button>
        </>
      }
    >
      <p
        className={`text-sm mb-4 ${
          warning.hasUploadedImages ? 'text-err-400' : 'text-ink-300'
        }`}
      >
        {warning.body}
      </p>

      {warning.requiresAcknowledge && (
        <label className="flex items-start gap-2 mb-1 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={acknowledgeReplace}
            onChange={(e) => onAcknowledgeChange(e.target.checked)}
            className="mt-0.5 h-4 w-4 rounded border-white/20 bg-white/[0.04] accent-[#C7FF3D]"
            aria-describedby="regenerate-ack-help"
          />
          <span id="regenerate-ack-help" className="text-sm text-ink-100">
            {warning.checkboxLabel}
          </span>
        </label>
      )}

      {confirmDisabled && (
        <p
          id="regenerate-confirm-help"
          className="sr-only"
          role="status"
          aria-live="polite"
        >
          {disabledReason}
        </p>
      )}
    </Modal>
  );
}
