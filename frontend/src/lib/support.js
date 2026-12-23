// The one place to change the support address shown across the website.
export const SUPPORT_EMAIL = 'support@intervox.site'
export const SUPPORT_MAILTO = `mailto:${SUPPORT_EMAIL}`

// For failures that aren't the user's doing (no connection, server errors):
// says where to get help. Alerts turn the address into a link (SupportText).
export function withSupport(message) {
  const text = message.trim().replace(/[.!]$/, '')
  if (/try again$/i.test(text)) return `${text}, or email ${SUPPORT_EMAIL}.`
  return `${text}. If this keeps happening, email ${SUPPORT_EMAIL}.`
}
