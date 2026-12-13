import { describe, expect, it } from 'vitest'

import { conversationPassHeaders, isConversationPass } from './conversationPass'

const PASS = 'v1.1799732014.' + 'A'.repeat(43)

describe('conversation pass header', () => {
  it('shows a pass in the Authorization header', () => {
    expect(conversationPassHeaders(PASS)).toEqual({ Authorization: `Conversation ${PASS}` })
    expect(conversationPassHeaders(`  ${PASS} `)).toEqual({ Authorization: `Conversation ${PASS}` })
  })

  it('sends nothing when there is no pass', () => {
    expect(conversationPassHeaders()).toEqual({})
    expect(conversationPassHeaders(null)).toEqual({})
    expect(conversationPassHeaders('')).toEqual({})
  })

  it('never puts anything else from the address bar into a header', () => {
    for (const junk of ['Bearer abc', 'v1.x.y', `${PASS}\r\nX-Evil: 1`, 'a'.repeat(500), 'v2.1.' + 'A'.repeat(43)]) {
      expect(isConversationPass(junk)).toBe(false)
      expect(conversationPassHeaders(junk)).toEqual({})
    }
  })
})
