import { Fragment } from 'react'
import { SUPPORT_EMAIL, SUPPORT_MAILTO } from '../lib/support'

export function SupportLink() {
  return (
    <a href={SUPPORT_MAILTO} className="font-semibold underline underline-offset-2">
      {SUPPORT_EMAIL}
    </a>
  )
}

// Plain text in which the support address, if mentioned, is a mailto link.
export function SupportText({ text }) {
  if (typeof text !== 'string') return text
  return text.split(SUPPORT_EMAIL).map((part, i) => (
    <Fragment key={i}>
      {i > 0 && <SupportLink />}
      {part}
    </Fragment>
  ))
}

export function SupportFooter({ className = '' }) {
  return (
    <footer
      className={`px-4 pt-4 pb-[calc(1.5rem+env(safe-area-inset-bottom))] text-center text-sm text-slate-600 print:hidden ${className}`}
    >
      Questions? Email <SupportLink />
    </footer>
  )
}
