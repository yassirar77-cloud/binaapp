// Remembers, per restaurant and phone number, the proof the server hands
// back when an order is placed. Sending it with a later lookup lets the
// server show this browser the details it saved itself. A phone number
// alone unlocks nothing.

const PREFIX = 'binaapp_customer_proof:'

// One spelling per number: 0123456789, +60123456789 and 60123456789 are the
// same phone (numbers are Malaysian throughout the order flow).
function digits(phone: string): string {
  const raw = (phone || '').replace(/\D/g, '')
  if (!raw || raw.startsWith('60')) return raw
  return `60${raw.replace(/^0+/, '')}`
}

function key(websiteId: string, phone: string): string {
  return `${PREFIX}${(websiteId || '').toLowerCase()}:${digits(phone)}`
}

function storage(): Storage | null {
  try {
    return typeof window !== 'undefined' ? window.localStorage : null
  } catch {
    return null
  }
}

export function saveCustomerProof(
  websiteId: string,
  phone: string,
  proof: string | null | undefined
): void {
  if (!proof || !websiteId || !digits(phone)) return
  try {
    storage()?.setItem(key(websiteId, phone), proof)
  } catch {
    // Storage full or blocked: the customer simply types their details again.
  }
}

export function readCustomerProof(websiteId: string, phone: string): string | null {
  if (!websiteId || !digits(phone)) return null
  try {
    return storage()?.getItem(key(websiteId, phone)) || null
  } catch {
    return null
  }
}

/** Headers for a customer lookup: the proof when this browser has one. */
export function customerProofHeaders(
  websiteId: string,
  phone: string
): Record<string, string> {
  const proof = readCustomerProof(websiteId, phone)
  return proof ? { Authorization: `Customer ${proof}` } : {}
}
