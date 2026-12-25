// @vitest-environment jsdom
/**
 * Typing in the "Buat aduan baru" box.
 *
 * Found by the owner on 25 Dec 2026: after every letter typed in
 * "Terangkan masalah anda", the cursor left the box and he had to click
 * back in. The pop-up frame re-ran its "put the cursor on the first
 * button" step each time the form re-drew, which is every letter.
 */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { NewDisputeForm } from './NewDisputeForm'

vi.mock('./useDisputeMutations', () => ({
  useDisputeMutations: () => ({ createDispute: vi.fn(), submitting: false }),
}))

afterEach(cleanup)

function open() {
  render(
    <NewDisputeForm open onClose={() => {}} websites={[]} onSubmitted={() => {}} onShowToast={() => {}} />,
  )
  return screen.getByPlaceholderText(/Sila terangkan masalah/) as HTMLTextAreaElement
}

async function settle() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 5))
  })
}

describe('the complaint box keeps the cursor while typing', () => {
  it('stays in the box after each letter', async () => {
    const box = open()
    await settle()
    box.focus()
    expect(document.activeElement).toBe(box)

    for (const text of ['l', 'la', 'lam', 'lama', 'laman saya tidak boleh dibuka']) {
      fireEvent.change(box, { target: { value: text } })
      await settle()
      expect(document.activeElement, `after typing "${text}"`).toBe(box)
    }
    expect(box.value).toBe('laman saya tidak boleh dibuka')
  })

  it('says how many letters are needed while the button is still off', async () => {
    const box = open()
    await settle()
    expect(screen.getByText(/Sekurang-kurangnya 10 aksara/)).toBeTruthy()
    const send = screen.getByText('Hantar aduan').closest('button') as HTMLButtonElement
    expect(send.disabled).toBe(true)

    fireEvent.click(screen.getByText('Masalah Teknikal'))
    fireEvent.change(box, { target: { value: 'laman saya tidak boleh dibuka' } })
    await settle()
    expect(screen.queryByText(/Sekurang-kurangnya 10 aksara/)).toBeNull()
    expect(send.disabled).toBe(false)
  })

  it('Escape still closes it', async () => {
    const onClose = vi.fn()
    render(
      <NewDisputeForm open onClose={onClose} websites={[]} onSubmitted={() => {}} onShowToast={() => {}} />,
    )
    await settle()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalled()
  })
})
