import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { formatDate, PLAN_LABELS } from '../lib/billing'

// Back from Stripe Checkout (T-204): ask the server to check the payment now,
// so Premium shows even if Stripe's webhook hasn't arrived yet.
export default function BillingSuccess() {
  const [params] = useSearchParams()
  const { refreshBilling } = useAuth()
  const [billing, setBilling] = useState(null)
  const [error, setError] = useState('')
  const sessionId = params.get('session_id') || ''

  useEffect(() => {
    let stop = false
    api('/billing/sync', { method: 'POST', body: { session_id: sessionId } })
      .then((d) => {
        if (stop) return
        setBilling(d.billing)
        refreshBilling()
      })
      .catch((err) => !stop && setError(err.message))
    return () => {
      stop = true
    }
  }, [sessionId, refreshBilling])

  return (
    <section className="card mx-auto max-w-lg space-y-4 p-8 text-center">
      {!billing && !error && <p className="text-slate-600">Checking your payment…</p>}
      {billing?.premium && (
        <>
          <p className="text-4xl" aria-hidden="true">
            🎉
          </p>
          <h1 className="text-2xl font-extrabold text-ink">You’re Premium</h1>
          <p className="text-slate-600">
            {PLAN_LABELS[billing.plan]}
            {billing.premium_until &&
              (billing.plan === 'pass'
                ? `, until ${formatDate(billing.premium_until)}.`
                : `, renewing on ${formatDate(billing.premium_until)}.`)}
          </p>
          <Link to="/setup" className="btn-primary">
            Start a practice interview
          </Link>
        </>
      )}
      {billing && !billing.premium && (
        <>
          <h1 className="text-2xl font-extrabold text-ink">Payment received</h1>
          <p className="text-slate-600">
            It can take a minute for Premium to switch on. Refresh this page shortly.
          </p>
        </>
      )}
      {error && (
        <p role="alert" className="text-sm font-medium text-red-700">
          {error}
        </p>
      )}
    </section>
  )
}
