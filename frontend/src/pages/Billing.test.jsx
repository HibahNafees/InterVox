import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { AuthProvider } from '../lib/auth'
import { isNativeApp } from '../lib/native'

vi.mock('../lib/native', () => ({ isNativeApp: vi.fn(() => false) }))

// Premium and the free allowances on the website (T-204).

const ALLOWANCES = {
  interview: { free: 1, used: 0, left: 1, max_minutes: 30 },
  decoder: { free: 3, used: 1, left: 2, max_minutes: null },
  lab: { free: 0, used: 0, left: 0, max_minutes: null },
  retry: { free: 3, used: 3, left: 0, max_minutes: null },
}
const FREE = {
  mode: 'test',
  premium: false,
  plan: null,
  status: null,
  premium_until: null,
  cancel_at_period_end: false,
  pass_ends_soon: false,
  has_customer: false,
  allowances: ALLOWANCES,
}
const ADA = { id: 1, name: 'Ada Lovelace', email: 'ada@example.com' }
const PLANS = [
  { plan: 'monthly', name: 'Premium Monthly', amount: 1999, currency: 'usd', interval: 'month', one_time: false, save_percent: 0 },
  { plan: 'pass', name: '3-Month Pass', amount: 4499, currency: 'usd', interval: null, one_time: true, days: 90, save_percent: 24 },
  { plan: 'yearly', name: 'Premium Yearly', amount: 12999, currency: 'usd', interval: 'year', one_time: false, save_percent: 45 },
]

// Routes not listed answer 404 (pages load things these tests don't look at).
function respond(routes) {
  const calls = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url, opts = {}) => {
      const key = `${opts.method || 'GET'} ${url}`
      calls.push({ key, opts })
      const hit = routes[key] ?? [404, { error: 'Not found' }]
      const [status, body] = typeof hit === 'function' ? hit(opts) : hit
      return { ok: status < 400, status, json: async () => body }
    }),
  )
  return calls
}

function renderAt(path, { signedIn = true } = {}) {
  if (signedIn) localStorage.setItem('mi_token', 'tok')
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => isNativeApp.mockReturnValue(false))
afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('pricing', () => {
  it('shows the three plans with savings and opens Stripe Checkout', async () => {
    const calls = respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: FREE } }],
      'GET /api/billing/plans': [200, { plans: PLANS }],
      'POST /api/billing/checkout': [200, { url: 'https://checkout.stripe.test/cs_1' }],
    })
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    renderAt('/pricing')
    expect(await screen.findByText('$19.99 / month')).toBeInTheDocument()
    expect(screen.getByText('$44.99 once')).toBeInTheDocument()
    expect(screen.getByText('Save 45%')).toBeInTheDocument()
    expect(screen.getByText('Save 24%')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Choose Premium Yearly' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://checkout.stripe.test/cs_1'))
    const call = calls.find((c) => c.key === 'POST /api/billing/checkout')
    expect(JSON.parse(call.opts.body)).toEqual({ plan: 'yearly' })
  })

  const MONTHLY = {
    ...FREE,
    premium: true,
    plan: 'monthly',
    status: 'active',
    premium_until: '2027-01-14T21:00:00Z',
    has_customer: true,
    allowances: null,
  }

  it('a renewing plan must be cancelled before a pass (T-209)', async () => {
    respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: MONTHLY } }],
      'GET /api/billing/plans': [200, { plans: PLANS }],
    })
    renderAt('/pricing')
    expect(await screen.findByRole('button', { name: 'Choose 3-Month Pass' })).toBeDisabled()
    expect(screen.getByText(/cancel Premium Monthly in Manage billing first/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Choose Premium Yearly' })).toBeDisabled()
  })

  it('after cancelling, the pass can be bought and starts when the plan ends (T-209)', async () => {
    const calls = respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: { ...MONTHLY, cancel_at_period_end: true } } }],
      'GET /api/billing/plans': [200, { plans: PLANS }],
      'POST /api/billing/checkout': [200, { url: 'https://checkout.stripe.test/cs_p' }],
    })
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    renderAt('/pricing')
    const pass = await screen.findByRole('button', { name: 'Choose 3-Month Pass' })
    expect(pass).toBeEnabled()
    expect(screen.getByText(/Starts when Premium Monthly ends on/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Choose Premium Monthly' })).toBeDisabled()
    await userEvent.click(pass)
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://checkout.stripe.test/cs_p'))
    const call = calls.find((c) => c.key === 'POST /api/billing/checkout')
    expect(JSON.parse(call.opts.body)).toEqual({ plan: 'pass' })
  })

  it('a pass waiting after a cancelled plan shows on Pricing (T-209)', async () => {
    const queued = { ...MONTHLY, cancel_at_period_end: true, pass_until: '2027-04-14T21:00:00Z' }
    respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: queued } }],
      'GET /api/billing/plans': [200, { plans: PLANS }],
    })
    renderAt('/pricing')
    expect(await screen.findByText(/Then your 3-Month Pass runs until/)).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Add 90 more days' })).toBeEnabled()
  })

  it('has no buttons inside the Android app', async () => {
    isNativeApp.mockReturnValue(true)
    respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: FREE } }],
      'GET /api/billing/plans': [200, { plans: PLANS }],
    })
    renderAt('/pricing')
    expect(await screen.findByText('$19.99 / month')).toBeInTheDocument()
    expect(screen.getByText('www.intervox.site/pricing')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Choose/ })).toBeNull()
  })

  it('says Premium is not available while payments are off', async () => {
    respond({ 'GET /api/auth/me': [200, { user: ADA }] })
    renderAt('/pricing')
    expect(await screen.findByText('Premium isn’t available yet.')).toBeInTheDocument()
  })
})

describe('free allowances', () => {
  it('a 402 opens the upgrade dialog, which leads to the plans', async () => {
    respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: FREE } }],
      'GET /api/billing/me': [200, { billing: FREE }],
      'GET /api/billing/plans': [200, { plans: PLANS }],
      'POST /api/decoder': [
        402,
        {
          error: "You've used your 3 free decodes. Upgrade to Premium to keep practicing.",
          code: 'payment_required',
          feature: 'decoder',
          upgrade_url: '/pricing',
        },
      ],
    })
    renderAt('/decoder')
    expect(await screen.findByText('2 of 3 free decodes left')).toBeInTheDocument()
    await userEvent.click(await screen.findByLabelText('Job description'))
    await userEvent.paste('We want a backend engineer who will work with stakeholders. '.repeat(5))
    await userEvent.click(screen.getByRole('button', { name: 'Decode this job' }))
    const dialog = await screen.findByRole('alertdialog')
    expect(within(dialog).getByText('Upgrade to Premium')).toBeInTheDocument()
    expect(within(dialog).getByText(/used your 3 free decodes/)).toBeInTheDocument()
    expect(within(dialog).getByRole('link', { name: 'support@intervox.site' })).toHaveAttribute(
      'href',
      'mailto:support@intervox.site',
    )
    await userEvent.click(within(dialog).getByRole('button', { name: 'See plans' }))
    expect(await screen.findByText('$19.99 / month')).toBeInTheDocument()
  })

  it('shows chips only where payments apply', async () => {
    respond({ 'GET /api/auth/me': [200, { user: ADA }] })
    renderAt('/lab')
    await screen.findByText('Prepare, debate, compare')
    expect(screen.queryByText(/Chat Lab is part of Premium/)).toBeNull()
    expect(screen.queryByRole('link', { name: 'Premium' })).toBeNull()
  })

  it('marks Chat Lab as Premium and adds Premium to the menu', async () => {
    respond({ 'GET /api/auth/me': [200, { user: { ...ADA, billing: FREE } }] })
    renderAt('/lab')
    expect(await screen.findByText('Chat Lab is part of Premium')).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Premium' }).length).toBeGreaterThan(0)
  })

  it('the dashboard lists free uses left', async () => {
    respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: FREE } }],
      'GET /api/sessions': [200, { sessions: [] }],
      'GET /api/stats': [200, { stats: null }],
    })
    renderAt('/')
    const card = (await screen.findByText('Free uses left')).closest('.card')
    expect(within(card).getByText('decodes')).toBeInTheDocument()
    expect(within(card).getByText('2 of 3')).toBeInTheDocument()
    expect(within(card).queryByText(/Chat Lab/)).toBeNull()
  })

  it('reminds a pass holder 3 days before the pass ends', async () => {
    const pass = {
      ...FREE,
      premium: true,
      plan: 'pass',
      status: 'paid',
      premium_until: '2026-12-11T12:00:00Z',
      pass_ends_soon: true,
      allowances: null,
    }
    respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: pass } }],
      'GET /api/sessions': [200, { sessions: [] }],
      'GET /api/stats': [200, { stats: null }],
    })
    renderAt('/')
    expect(await screen.findByText(/Your Premium pass ends on/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Buy another pass or choose a plan' })).toHaveAttribute('href', '/pricing')
    expect(screen.queryByText('Free uses left')).toBeNull()
  })
})

describe('account and checkout return', () => {
  it('Account shows the plan and opens Manage billing', async () => {
    const monthly = {
      ...FREE,
      premium: true,
      plan: 'monthly',
      status: 'active',
      premium_until: '2027-01-09T00:00:00Z',
      has_customer: true,
      allowances: null,
    }
    respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: monthly } }],
      'POST /api/billing/portal': [200, { url: 'https://billing.stripe.test/p' }],
    })
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    renderAt('/account')
    expect(await screen.findByText(/Premium Monthly, renews on/)).toBeInTheDocument()
    expect(screen.getByText(/subscription is cancelled at once/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Manage billing' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://billing.stripe.test/p'))
  })

  it('a cancelled plan links from Account and the menu to Pricing for a pass (T-212)', async () => {
    const cancelled = {
      ...FREE,
      premium: true,
      plan: 'monthly',
      status: 'active',
      premium_until: '2027-01-14T21:00:00Z',
      cancel_at_period_end: true,
      has_customer: true,
      allowances: null,
    }
    respond({ 'GET /api/auth/me': [200, { user: { ...ADA, billing: cancelled } }] })
    renderAt('/account')
    expect(await screen.findByText(/Premium Monthly, cancelled: Premium ends on/)).toBeInTheDocument()
    const link = screen.getByRole('link', { name: 'buy a 3-Month Pass that starts when it ends' })
    expect(link).toHaveAttribute('href', '/pricing')
    expect(screen.getAllByRole('link', { name: 'Plans' })[0]).toHaveAttribute('href', '/pricing')
  })

  it('a renewing plan has no pass link on Account', async () => {
    const monthly = { ...FREE, premium: true, plan: 'monthly', status: 'active', premium_until: '2027-01-14T21:00:00Z', has_customer: true, allowances: null }
    respond({ 'GET /api/auth/me': [200, { user: { ...ADA, billing: monthly } }] })
    renderAt('/account')
    expect(await screen.findByText(/Premium Monthly, renews on/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /3-Month Pass/ })).toBeNull()
  })

  it('the success page checks the payment and says Premium is on', async () => {
    const premium = { ...FREE, premium: true, plan: 'pass', status: 'paid', premium_until: '2027-03-09T00:00:00Z', allowances: null }
    const calls = respond({
      'GET /api/auth/me': [200, { user: { ...ADA, billing: FREE } }],
      'POST /api/billing/sync': [200, { billing: premium }],
      'GET /api/billing/me': [200, { billing: premium }],
    })
    renderAt('/billing/success?session_id=cs_test_1')
    expect(await screen.findByText('You’re Premium')).toBeInTheDocument()
    expect(screen.getByText(/3-Month Pass, until/)).toBeInTheDocument()
    const sync = calls.find((c) => c.key === 'POST /api/billing/sync')
    expect(JSON.parse(sync.opts.body)).toEqual({ session_id: 'cs_test_1' })
  })
})
