import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { formatDate, LABELS, planLine } from '../lib/billing'
import { isNativeApp } from '../lib/native'
import { SupportText } from './Support'

// The dashboard's billing parts (T-204): a reminder when a pass is ending and
// the free uses left. Nothing shows unless payments apply to the account.
export function DashboardBilling() {
  const { user } = useAuth()
  const billing = user?.billing
  if (!billing) return null
  if (billing.premium) {
    if (!billing.pass_ends_soon) return null
    return (
      <div role="status" className="card border border-amber-200 bg-amber-50 p-5 text-sm text-amber-900">
        Your Premium pass ends on {formatDate(billing.premium_until)}.{' '}
        {isNativeApp() ? (
          'Buy another pass or choose a plan on the website (www.intervox.site/pricing) to keep practicing.'
        ) : (
          <>
            <Link to="/pricing" className="font-semibold underline">
              Buy another pass or choose a plan
            </Link>{' '}
            to keep practicing.
          </>
        )}
      </div>
    )
  }
  const rows = Object.entries(billing.allowances || {}).filter(([, a]) => a.free > 0)
  return (
    <div className="card space-y-3 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-bold text-ink">Free uses left</h2>
        {!isNativeApp() && (
          <Link to="/pricing" className="text-sm font-semibold text-brand-700 underline">
            Go Premium for unlimited practice
          </Link>
        )}
      </div>
      <ul className="grid gap-2 text-sm text-slate-700 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map(([feature, a]) => (
          <li key={feature} className="flex justify-between gap-2 rounded-lg bg-surface px-3 py-2 ring-1 ring-line">
            <span className="capitalize">{LABELS[feature][a.free === 1 ? 0 : 1]}</span>
            <span className={a.left ? 'font-semibold text-ink' : 'text-slate-500'}>
              {a.left} of {a.free}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

// Account: the plan, when it renews or ends, and Manage billing (Stripe's portal).
export function AccountBilling() {
  const { user } = useAuth()
  const billing = user?.billing
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (!billing) return null

  async function manage() {
    setError('')
    setBusy(true)
    try {
      const { url } = await api('/billing/portal', { method: 'POST' })
      window.location.assign(url)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  const cancelled = billing.cancel_at_period_end
  const hasPass = billing.plan === 'pass' || Boolean(billing.pass_until)
  return (
    <div className="card space-y-3 p-6 text-sm text-slate-700">
      <h2 className="text-lg font-bold text-slate-900">Plan</h2>
      {billing.premium ? (
        <p>{planLine(billing)}</p>
      ) : (
        <p>
          Free.{' '}
          {isNativeApp() ? (
            'Premium is available on the website: www.intervox.site/pricing'
          ) : (
            <Link to="/pricing" className="font-semibold text-brand-700 underline">
              See Premium plans
            </Link>
          )}
        </p>
      )}
      {billing.premium && !isNativeApp() && (cancelled || hasPass) && (
        // The portal can renew a plan but never sells a pass: point to Pricing (T-212).
        <p>
          {cancelled && !hasPass ? 'Want Premium to continue? Renew it in Manage billing, or ' : 'Need more time? '}
          <Link to="/pricing" className="font-semibold text-brand-700 underline">
            {cancelled && !hasPass
              ? 'buy a 3-Month Pass that starts when it ends'
              : 'add 90 more days with another pass'}
          </Link>
          .
        </p>
      )}
      {billing.status === 'past_due' && (
        <p className="font-medium text-red-700">Your last payment didn't go through. Update your card to keep Premium.</p>
      )}
      {billing.has_customer && !isNativeApp() && (
        <button type="button" className="btn-secondary" onClick={manage} disabled={busy}>
          {busy ? 'Opening…' : 'Manage billing'}
        </button>
      )}
      {error && (
        <p role="alert" className="text-red-700">
          <SupportText text={error} />
        </p>
      )}
    </div>
  )
}
