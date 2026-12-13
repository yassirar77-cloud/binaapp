/**
 * Upload one image to the backend (POST /api/upload-image).
 *
 * The route requires a signed-in user: the Bearer token goes on every call.
 * The backend decides what an image is from the file's bytes (JPG, PNG or
 * WebP, up to 10MB) and answers with a Malay `detail` when it refuses one.
 */
import { API_BASE_URL } from '@/lib/env'

export const UPLOAD_LOGIN_MESSAGE = 'Sila log masuk semula untuk memuat naik gambar.'
/** Shown to a visitor who has no account yet and tries to add a photo. */
export const UPLOAD_SIGN_IN_MESSAGE =
  'Log masuk dahulu untuk memuat naik gambar. Butiran kedai boleh diisi tanpa akaun.'
export const UPLOAD_FAILED_MESSAGE = 'Gagal muat naik gambar. Sila cuba lagi.'

export type TokenSource = () => Promise<string | null> | string | null

/** The message to show for a failed upload, from the status and body. */
export function uploadErrorMessage(status: number, body: unknown): string {
  if (status === 401 || status === 403) return UPLOAD_LOGIN_MESSAGE
  if (body && typeof body === 'object') {
    const { detail, error } = body as { detail?: unknown; error?: unknown }
    if (typeof detail === 'string' && detail) return detail
    if (typeof error === 'string' && error) return error
  }
  return UPLOAD_FAILED_MESSAGE
}

/** Upload `file`; resolves with its URL or throws an Error to show. */
export async function uploadImageFile(
  file: File,
  getToken: TokenSource,
  fetchImpl: typeof fetch = fetch,
): Promise<string> {
  const token = await getToken()
  if (!token) throw new Error(UPLOAD_LOGIN_MESSAGE)

  const formData = new FormData()
  formData.append('file', file)

  const res = await fetchImpl(`${API_BASE_URL}/api/upload-image`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: formData,
  })

  let body: unknown = null
  try {
    body = await res.json()
  } catch {
    body = null
  }

  const data = body as { success?: boolean; url?: string } | null
  if (res.ok && data?.success && data.url) return data.url
  throw new Error(uploadErrorMessage(res.status, body))
}
