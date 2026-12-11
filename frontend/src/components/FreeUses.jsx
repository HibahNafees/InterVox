import { Link } from 'react-router-dom'
import { useAuth } from '../lib/auth'
import { allowance, usesLeftText } from '../lib/billing'
import { isNativeApp } from '../lib/native'

// A small chip next to a feature: how many free uses are left (T-204).
// Shows nothing for Premium, admins, demo, or while payments are off.
export default function FreeUses({ feature, className = '' }) {
  const { user } = useAuth() ?? {}
  const text = usesLeftText(user?.billing, feature)
  if (!text) return null
  const out = allowance(user.billing, feature).left === 0
  return (
    <span
      className={`chip inline-flex items-center gap-2 ${
        out ? 'bg-amber-50 text-amber-900 ring-1 ring-amber-200' : 'bg-surface text-slate-700 ring-1 ring-line'
      } ${className}`}
    >
      {text}
      {out && !isNativeApp() && (
        <Link to="/pricing" className="font-semibold text-brand-700 underline">
          See plans
        </Link>
      )}
    </span>
  )
}
