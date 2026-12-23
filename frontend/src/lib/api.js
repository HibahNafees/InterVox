import { withSupport } from './support'

const BASE_URL = import.meta.env.VITE_API_URL ?? ''
const TOKEN_KEY = 'mi_token'

export function getToken() {
  try {
    return localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function setToken(token) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    // Storage unavailable (private mode); the user just stays logged in for this tab.
  }
}

// While an admin views the demo (T-166), their own token waits here.
const ADMIN_TOKEN_KEY = 'mi_admin_token'

export function getAdminToken() {
  try {
    return localStorage.getItem(ADMIN_TOKEN_KEY)
  } catch {
    return null
  }
}

export function setAdminToken(token) {
  try {
    if (token) localStorage.setItem(ADMIN_TOKEN_KEY, token)
    else localStorage.removeItem(ADMIN_TOKEN_KEY)
  } catch {
    // Storage unavailable: Back to admin falls back to signing in again.
  }
}

export class ApiError extends Error {
  constructor(message, status, data = {}) {
    super(message)
    this.status = status
    // 'payment_required' (402) when a free allowance is used up (T-204).
    this.code = data.code
    this.feature = data.feature
  }
}

// Billing events (T-204): a 402 opens the upgrade dialog wherever it happens,
// and a finished POST may have used a free allowance, so the counts refresh.
export const PAYMENT_REQUIRED_EVENT = 'intervox:payment-required'
export const MAYBE_USED_EVENT = 'intervox:maybe-used'

function emit(name, detail) {
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(name, { detail }))
}

export async function api(path, { method = 'GET', body } = {}) {
  const headers = {}
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData
  if (body !== undefined && !isForm) headers['Content-Type'] = 'application/json'
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`

  let res
  try {
    res = await fetch(`${BASE_URL}/api${path}`, {
      method,
      headers,
      body: body === undefined || isForm ? body : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(withSupport('Cannot reach InterVox. Check your connection and try again.'), 0)
  }

  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    // The API's own explanations (4xx) stand alone; failures also say where to get help.
    const message =
      data.error && res.status < 500 ? data.error : withSupport(data.error || 'Something went wrong. Try again.')
    const err = new ApiError(message, res.status, data)
    if (res.status === 402 && data.code === 'payment_required') emit(PAYMENT_REQUIRED_EVENT, data)
    throw err
  }
  if (method !== 'GET' && !path.startsWith('/billing')) emit(MAYBE_USED_EVENT, { path })
  return data
}
