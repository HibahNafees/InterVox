import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import GoogleSignIn from './GoogleSignIn'
import { SupportText } from './Support'

const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])'

// Guests browse and fill in forms freely; this opens over the page when they
// submit (T-179), so nothing they entered is lost. Signing in (email, sign-up
// or Google) closes it through the auth provider, and the action carries on.
export default function SignInDialog({ reason, login, signup, onCancel }) {
  const [mode, setMode] = useState('signup')
  const [values, setValues] = useState({ name: '', email: '', password: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const box = useRef(null)
  const titleId = useId()

  useEffect(() => {
    const before = document.activeElement
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    box.current?.querySelector('input')?.focus()
    return () => {
      document.body.style.overflow = overflow
      if (before && typeof before.focus === 'function') before.focus()
    }
  }, [])

  async function submit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      if (mode === 'login') await login(values.email, values.password)
      else await signup(values.name, values.email, values.password)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  function dismiss() {
    if (!busy) onCancel()
  }

  function onKeyDown(e) {
    if (e.key === 'Escape') {
      e.stopPropagation()
      dismiss()
      return
    }
    if (e.key !== 'Tab') return
    const items = [...box.current.querySelectorAll(FOCUSABLE)]
    if (!items.length) return
    const first = items[0]
    const last = items[items.length - 1]
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault()
      last.focus()
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault()
      first.focus()
    }
  }

  const fields =
    mode === 'login'
      ? [
          ['email', 'Email', 'email', 'email'],
          ['password', 'Password', 'password', 'current-password'],
        ]
      : [
          ['name', 'Name', 'text', 'name'],
          ['email', 'Email', 'email', 'email'],
          ['password', 'Password (8+ characters)', 'password', 'new-password'],
        ]

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 px-4 py-6 backdrop-blur-sm"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) dismiss()
      }}
    >
      <div
        ref={box}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={onKeyDown}
        className="card w-full max-w-sm space-y-4 p-6"
      >
        <div>
          <h2 id={titleId} className="text-xl font-extrabold text-ink">
            {mode === 'login' ? 'Log in to continue' : 'Create a free account to continue'}
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            {reason || 'Sign in to continue.'} Everything you entered stays as it is.
          </p>
        </div>
        <GoogleSignIn onError={setError} />
        <form onSubmit={submit} className="space-y-3">
          {fields.map(([name, label, type, autoComplete]) => (
            <label key={name} className="block text-sm">
              <span className="font-medium text-slate-700">{label}</span>
              <input
                type={type}
                name={name}
                autoComplete={autoComplete}
                required
                minLength={name === 'password' && mode === 'signup' ? 8 : undefined}
                value={values[name]}
                onChange={(e) => setValues((v) => ({ ...v, [name]: e.target.value }))}
                className="field mt-1.5"
              />
            </label>
          ))}
          {error && (
            <p role="alert" className="text-sm text-red-600">
              <SupportText text={error} />
            </p>
          )}
          <button type="submit" disabled={busy} className="btn-primary w-full">
            {busy ? 'Please wait…' : mode === 'login' ? 'Log in and continue' : 'Sign up and continue'}
          </button>
        </form>
        <p className="text-center text-sm text-slate-600">
          {mode === 'login' ? 'New here? ' : 'Already have an account? '}
          <button
            type="button"
            onClick={() => {
              setMode(mode === 'login' ? 'signup' : 'login')
              setError('')
            }}
            className="font-semibold text-brand-700 hover:underline"
          >
            {mode === 'login' ? 'Create an account' : 'Log in'}
          </button>
        </p>
        <button type="button" onClick={dismiss} disabled={busy} className="btn-link mx-auto block text-sm">
          Not now
        </button>
      </div>
    </div>,
    document.body,
  )
}
