import { useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { PAYMENT_REQUIRED_EVENT } from '../lib/api'
import { PRICING_URL } from '../lib/billing'
import { isNativeApp } from '../lib/native'
import { SUPPORT_EMAIL } from '../lib/support'
import { useDialogs } from './ConfirmDialog'

// Any 402 from the API (a free allowance used up, T-204) opens this, so every
// feature gets the same friendly message without its own handling.
export default function UpgradeDialog() {
  const { confirm } = useDialogs()
  const navigate = useNavigate()

  useEffect(() => {
    let open = false
    async function onPaymentRequired(e) {
      if (open) return
      open = true
      const app = isNativeApp()
      const message = e.detail?.error || 'This is part of Premium.'
      const help = `Questions? Email ${SUPPORT_EMAIL}`
      const ok = await confirm({
        title: 'Upgrade to Premium',
        message: app
          ? `${message} Premium is available on the website: www.intervox.site/pricing. ${help}`
          : `${message} ${help}`,
        confirmLabel: app ? 'Open the website' : 'See plans',
        cancelLabel: 'Not now',
      })
      open = false
      if (!ok) return
      if (app) window.open(PRICING_URL, '_blank', 'noopener')
      else navigate('/pricing')
    }
    window.addEventListener(PAYMENT_REQUIRED_EVENT, onPaymentRequired)
    return () => window.removeEventListener(PAYMENT_REQUIRED_EVENT, onPaymentRequired)
  }, [confirm, navigate])

  return null
}
