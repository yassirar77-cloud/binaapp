/**
 * A customer chats without a login. The server hands the browser that
 * starts a conversation a pass for it; the browser shows that pass on
 * later chat requests in the Authorization header (a header published
 * pages are already allowed to send).
 */

const PASS_SHAPE = /^v1\.\d{1,12}\.[A-Za-z0-9_-]{20,80}$/

export function isConversationPass(value: unknown): value is string {
  return typeof value === 'string' && PASS_SHAPE.test(value.trim())
}

/** Header a customer's browser shows for its own conversation. */
export function conversationPassHeaders(accessPass?: string | null): Record<string, string> {
  const pass = (accessPass || '').trim()
  return isConversationPass(pass) ? { Authorization: `Conversation ${pass}` } : {}
}
