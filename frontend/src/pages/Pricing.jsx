import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { formatDate, money, PLAN_LABELS, planLine } from '../lib/billing'
import { isNativeApp } from '../lib/native'
import { SupportLink, SupportText } from '../components/Support'

const PERKS = [
  'Unlimited interviews up to 60 minutes, in every mode',
  'Pressure, panel, negotiation and reverse interviews',
  'Coding and system design rounds',
  'Try again, debriefs, the JD decoder and every extra',
  'Chat Lab',
]

const BLURB = {
  monthly: 'Billed every month. Cancel any time.',
  pass: 'Pay once for 90 days. No renewal.',
  yearly: 'Billed once a year. Cancel any time.',
}

function priceLine(p) {
  if (p.one_time) return `${money(p.amount, p.currency)} once`
  return `${money(p.amount, p.currency)} / ${p.interval}`
}

// Premium plans (T-204). Checkout happens on Stripe's own page; promo codes
// are entered there. Inside the Android app there are no buttons: Premium is
// bought on the website.
export default function Pricing() {
  const { user, requireAuth } = useAuth()
  const [plans, setPlans] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const app = isNativeApp()
  const billing = user?.billing
  const hasSubscription = billing?.premium && billing.plan !== 'pass'
  // A renewing plan has to be cancelled before a pass; a cancelled one lets the
  // pass start when it ends (T-209).
  const passBlocked = hasSubscription && !billing.cancel_at_period_end
  const passQueued = billing?.premium && (billing.plan === 'pass' || billing.pass_until)

  useEffect(() => {
    api('/billing/plans')
      .then((d) => setPlans(d.plans))
      .catch((err) => setError(err.status === 404 ? 'Premium isn’t available yet.' : err.message))
  }, [user?.id])

  async function choose(plan) {
    if (!(await requireAuth('Sign in to choose a plan.'))) return
    setError('')
    setBusy(plan)
    try {
      const { url } = await api('/billing/checkout', { method: 'POST', body: { plan } })
      window.location.assign(url)
    } catch (err) {
      setError(err.message)
      setBusy('')
    }
  }

  return (
    <section className="space-y-8">
      <header className="max-w-2xl">
        <p className="eyebrow">Premium</p>
        <h1 className="mt-2 text-4xl font-extrabold">Practice as much as you need</h1>
        <p className="mt-3 text-lg text-slate-600">
          Free accounts get a taste of every feature. Premium takes the limits off.
        </p>
      </header>

      {billing?.premium && (
        <p className="card p-5 text-sm text-slate-700">
          You have {planLine(billing)}{' '}
          {hasSubscription && (
            <Link to="/account" className="font-semibold text-brand-700 underline">
              Manage billing
            </Link>
          )}
        </p>
      )}

      {app && (
        <p className="card p-5 text-sm text-slate-700">
          Premium is available on the website: <strong>www.intervox.site/pricing</strong>
        </p>
      )}

      {error && (
        <p role="alert" className="text-sm font-medium text-red-700">
          <SupportText text={error} />
        </p>
      )}

      {plans && (
        <ul className="grid gap-4 md:grid-cols-3">
          {plans.map((p) => (
            <li key={p.plan} className="card flex flex-col gap-4 p-6">
              <div className="flex items-start justify-between gap-2">
                <h2 className="text-xl font-bold text-ink">{p.name}</h2>
                {p.save_percent > 0 && (
                  <span className="chip bg-accent-50 text-accent-700 ring-1 ring-accent-200">
                    Save {p.save_percent}%
                  </span>
                )}
              </div>
              <p className="text-3xl font-extrabold text-ink">{priceLine(p)}</p>
              <p className="text-sm text-slate-600">{BLURB[p.plan]}</p>
              <ul className="flex-1 space-y-1 text-sm text-slate-700">
                {PERKS.map((perk) => (
                  <li key={perk}>
                    <span aria-hidden="true">✓ </span>
                    {perk}
                  </li>
                ))}
              </ul>
              {!app && (
                <button
                  type="button"
                  className="btn-primary"
                  disabled={Boolean(busy) || (p.plan === 'pass' ? passBlocked : hasSubscription)}
                  onClick={() => choose(p.plan)}
                >
                  {busy === p.plan
                    ? 'Opening checkout…'
                    : p.plan === 'pass' && passQueued
                      ? 'Add 90 more days'
                      : `Choose ${p.name}`}
                </button>
              )}
              {!app && p.plan === 'pass' && hasSubscription && (
                <p className="text-xs text-slate-600">
                  {passBlocked
                    ? `To switch, cancel ${PLAN_LABELS[billing.plan]} in Manage billing first. The pass then starts when it ends.`
                    : `Starts when ${PLAN_LABELS[billing.plan]} ends on ${formatDate(billing.premium_until)}.`}
                </p>
              )}
              {!app && p.plan !== 'pass' && hasSubscription && (
                <p className="text-xs text-slate-600">Switch between Monthly and Yearly in Manage billing.</p>
              )}
            </li>
          ))}
        </ul>
      )}

      {plans && (
        <p className="text-xs text-slate-500">
          Payments are handled by Stripe; InterVox never sees your card details. Prices are in US dollars;
          outside the US, the checkout page can show and charge your local currency. Have a promo code? Enter it
          on the checkout page. Daily limits still apply to keep the service fair for everyone. Scores are practice
          feedback, not a hiring assessment.
        </p>
      )}
      <p className="text-sm text-slate-600">
        Questions about Premium? Email <SupportLink />
      </p>
    </section>
  )
}
