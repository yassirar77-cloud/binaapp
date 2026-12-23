/**
 * The floating BinaBot button is fixed to the bottom-right corner, which is
 * where chat pages put their send button. It must stay off those pages.
 */
import { describe, it, expect } from 'vitest'
import { isSupportChatHidden } from './ChatWidget'

describe('isSupportChatHidden', () => {
  it.each(['/chat', '/chat/abc-123', '/dashboard/chat', '/ai-support/chat', '/delivery/x', '/tempah/x'])(
    'hides BinaBot on %s',
    (path) => expect(isSupportChatHidden(path)).toBe(true),
  )

  it.each(['/', '/dashboard', '/pesanan', '/ai-support', '/ai-chat-settings', null])(
    'keeps BinaBot on %s',
    (path) => expect(isSupportChatHidden(path)).toBe(false),
  )
})
