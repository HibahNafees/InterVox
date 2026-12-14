// Premium and the free allowances, as /auth/me reports them in user.billing
// (T-204). Nothing billing-related shows unless that block is there.

export const PRICING_URL = 'https://www.intervox.site/pricing'

// How each feature reads: [one, many] (matches backend billing.LABELS).
export const LABELS = {
  interview: ['interview', 'interviews'],
  reverse: ['reverse interview', 'reverse interviews'],
  pressure: ['pressure interview', 'pressure interviews'],
  panel: ['panel interview', 'panel interviews'],
  negotiation: ['negotiation practice', 'negotiation practices'],
  debrief: ['debrief', 'debriefs'],
  decoder: ['decode', 'decodes'],
  retry: ['Try again', 'Try agains'],
  coding: ['coding round', 'coding rounds'],
  system_design: ['system design round', 'system design rounds'],
  gap_analysis: ['gap analysis', 'gap analyses'],
  cheat_sheet: ['cheat sheet', 'cheat sheets'],
  thank_you: ['thank-you email', 'thank-you emails'],
  company_research: ['company research', 'company research runs'],
  questions_to_ask: ['questions-to-ask coach', 'questions-to-ask coach runs'],
  lab: ['Chat Lab', 'Chat Lab'],
}

export function allowance(billing, feature) {
  if (!billing || billing.premium) return null
  return billing.allowances?.[feature] ?? null
}

// "2 of 3 free decodes left", "1 free interview left (up to 30 min)", or null.
export function usesLeftText(billing, feature) {
  const a = allowance(billing, feature)
  if (!a) return null
  if (a.free === 0) return `${LABELS[feature][0]} is part of Premium`
  const [one, many] = LABELS[feature]
  const upTo = a.max_minutes ? ` (up to ${a.max_minutes} min)` : ''
  if (a.left === 0) return `No free ${a.free === 1 ? one : many} left`
  if (a.free === 1) return `1 free ${one} left${upTo}`
  return `${a.left} of ${a.free} free ${many} left${upTo}`
}

export function formatDate(iso) {
  if (!iso) return ''
  return new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' })
}

export function money(amount, currency = 'usd') {
  return new Intl.NumberFormat(undefined, { style: 'currency', currency: currency.toUpperCase() }).format(
    amount / 100,
  )
}

export const PLAN_LABELS = { monthly: 'Premium Monthly', yearly: 'Premium Yearly', pass: '3-Month Pass' }

// One sentence for the plan that runs now, and a pass waiting after it (T-209).
export function planLine(billing) {
  if (!billing?.premium) return ''
  const label = PLAN_LABELS[billing.plan]
  const ends = formatDate(billing.premium_until)
  if (billing.plan === 'pass') return `${label}, until ${ends}. A pass doesn’t renew.`
  if (!billing.cancel_at_period_end) return `${label}, renews on ${ends}.`
  const then = billing.pass_until ? ` Then your 3-Month Pass runs until ${formatDate(billing.pass_until)}.` : ''
  return billing.pass_until ? `${label}, cancelled: it ends on ${ends}.${then}` : `${label}, cancelled: Premium ends on ${ends}.`
}
