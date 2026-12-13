import { describe, expect, it, vi } from 'vitest'
import {
  UPLOAD_FAILED_MESSAGE,
  UPLOAD_LOGIN_MESSAGE,
  uploadErrorMessage,
  uploadImageFile,
} from './uploadImage'

const file = () => new File([new Uint8Array([1, 2, 3])], 'a.png', { type: 'image/png' })

function respond(status: number, body: unknown) {
  return vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }) as unknown as typeof fetch
}

describe('uploadImageFile', () => {
  it('sends the Bearer token and returns the url', async () => {
    const fetchImpl = respond(200, { success: true, url: 'https://res.cloudinary.com/x/a.png' })
    const url = await uploadImageFile(file(), async () => 'tok-1', fetchImpl)
    expect(url).toBe('https://res.cloudinary.com/x/a.png')
    const [target, init] = (fetchImpl as any).mock.calls[0]
    expect(String(target)).toContain('/api/upload-image')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer tok-1')
    expect(init.body).toBeInstanceOf(FormData)
  })

  it('does not call the backend without a token', async () => {
    const fetchImpl = respond(200, { success: true, url: 'x' })
    await expect(uploadImageFile(file(), () => null, fetchImpl)).rejects.toThrow(UPLOAD_LOGIN_MESSAGE)
    expect((fetchImpl as any).mock.calls.length).toBe(0)
  })

  it('surfaces the backend reason when a file is refused', async () => {
    const fetchImpl = respond(415, { detail: 'Format tidak disokong. Gunakan JPG, PNG atau WebP.' })
    await expect(uploadImageFile(file(), () => 'tok', fetchImpl)).rejects.toThrow('Format tidak disokong')
  })

  it('asks the user to sign in again on 401', async () => {
    const fetchImpl = respond(401, { detail: 'Could not validate credentials' })
    await expect(uploadImageFile(file(), () => 'old', fetchImpl)).rejects.toThrow(UPLOAD_LOGIN_MESSAGE)
  })

  it('fails closed on a 200 without a url', async () => {
    const fetchImpl = respond(200, { success: true })
    await expect(uploadImageFile(file(), () => 'tok', fetchImpl)).rejects.toThrow(UPLOAD_FAILED_MESSAGE)
  })
})

describe('uploadErrorMessage', () => {
  it('falls back to a generic message for unreadable bodies', () => {
    expect(uploadErrorMessage(500, null)).toBe(UPLOAD_FAILED_MESSAGE)
    expect(uploadErrorMessage(500, { detail: [{ msg: 'x' }] })).toBe(UPLOAD_FAILED_MESSAGE)
  })
  it('prefers detail, then error', () => {
    expect(uploadErrorMessage(413, { detail: 'Saiz fail melebihi 10MB.' })).toBe('Saiz fail melebihi 10MB.')
    expect(uploadErrorMessage(400, { error: 'x' })).toBe('x')
  })
})
