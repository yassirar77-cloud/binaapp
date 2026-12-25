'use client';

import { useEffect, useState } from 'react';
import { getStoredToken } from '@/lib/supabase';

const API_URL = process.env.NEXT_PUBLIC_API_URL || '';

export interface PlanFeatures {
  /**
   * Whether the user's plan includes rider/GPS delivery operations
   * (Bisnes/Pro, or grandfathered rider addon credits).
   * null = not known yet (loading, logged out, or fetch failed) — treat as
   * UNLOCKED in UIs to avoid flashing locks at paying users; the backend
   * remains the real gate.
   */
  hasRiderFeatures: boolean | null;
  /** Current plan name (e.g. 'starter', 'basic', 'pro'), null while unknown. */
  planName: string | null;
}

const UNKNOWN: PlanFeatures = { hasRiderFeatures: null, planName: null };

// Module-level cache: the dashboard header renders on many pages, and plan
// features change rarely (only via a payment round-trip that reloads the
// app), so one fetch per full page load is enough.
let cache: PlanFeatures | null = null;

// The request in flight, shared. The dashboard mounts this hook in several
// components at once (page, header, mobile shell): before any of them had
// an answer to cache, each sent its own identical request.
let inflight: Promise<PlanFeatures | null> | null = null;

async function fetchPlanFeatures(): Promise<PlanFeatures | null> {
  try {
    const token = getStoredToken();
    if (!token) return null;
    const res = await fetch(`${API_URL}/api/v1/subscription/usage`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) return null;
    const data = await res.json();
    const riders = data?.usage?.riders;
    if (!riders) return null;
    return {
      hasRiderFeatures: Boolean(
        riders.unlimited || (riders.limit ?? 0) > 0 || (riders.addon_credits ?? 0) > 0
      ),
      planName: data?.plan?.name ?? null,
    };
  } catch {
    // Fail open (unlocked UI) — the backend still enforces the gate.
    return null;
  }
}

function loadPlanFeatures(): Promise<PlanFeatures | null> {
  if (!inflight) {
    inflight = fetchPlanFeatures().then((next) => {
      if (next) cache = next;
      // A failed or logged-out attempt is not remembered: the next mount
      // asks again, as before.
      inflight = null;
      return next;
    });
  }
  return inflight;
}

export function usePlanFeatures(): PlanFeatures {
  const [features, setFeatures] = useState<PlanFeatures>(cache ?? UNKNOWN);

  useEffect(() => {
    if (cache) return;
    let cancelled = false;
    loadPlanFeatures().then((next) => {
      if (next && !cancelled) setFeatures(next);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return features;
}
