/** Outlets to try before giving up, so a failing API is not hit once per site. */
const MAX_ATTEMPTS = 3;

/**
 * Load the owner's riders with one request.
 *
 * Riders are shared by all of an owner's outlets: the backend answers
 * GET /delivery/admin/websites/{id}/riders with the riders of EVERY outlet
 * the owner has, whichever outlet is asked. So asking once per outlet only
 * repeats the same answer. Another outlet is tried only if a request fails.
 */
export async function loadOwnerRiders<T>(
  websiteIds: string[],
  load: (websiteId: string) => Promise<T[] | null>,
): Promise<T[]> {
  for (const id of websiteIds.slice(0, MAX_ATTEMPTS)) {
    try {
      return (await load(id)) ?? [];
    } catch (err) {
      console.warn(`[Riders] Failed to load riders via website ${id}:`, err);
    }
  }
  return [];
}
