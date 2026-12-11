import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import SignInDialog from '../components/SignInDialog'
import { MAYBE_USED_EVENT, api, getAdminToken, getToken, setAdminToken, setToken } from './api'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  // A one-line message for the login page (e.g. after deleting the account).
  const [notice, setNotice] = useState('')
  const [loading, setLoading] = useState(() => Boolean(getToken()))

  useEffect(() => {
    if (!getToken()) return
    api('/auth/me')
      .then((data) => setUser(data.user))
      .catch(async () => {
        setToken(null)
        // A demo view that expired (2 hours): back to the admin's own session.
        const admin = getAdminToken()
        setAdminToken(null)
        if (!admin) return
        setToken(admin)
        try {
          setUser((await api('/auth/me')).user)
        } catch {
          setToken(null)
        }
      })
      .finally(() => setLoading(false))
  }, [])

  // Billing (T-204): only accounts payments apply to have user.billing; after
  // their actions the free-use counts are read again (one request, debounced).
  const refreshBilling = useCallback(async () => {
    try {
      const { billing } = await api('/billing/me')
      setUser((u) => (u ? { ...u, billing } : u))
    } catch {
      // Billing isn't shown for this account (404) or the server is busy.
    }
  }, [])

  const hasBilling = Boolean(user?.billing)
  useEffect(() => {
    if (!hasBilling) return undefined
    let timer
    const onUse = () => {
      clearTimeout(timer)
      timer = setTimeout(refreshBilling, 400)
    }
    window.addEventListener(MAYBE_USED_EVENT, onUse)
    return () => {
      clearTimeout(timer)
      window.removeEventListener(MAYBE_USED_EVENT, onUse)
    }
  }, [hasBilling, refreshBilling])

  // Admin only (T-166): open a demo account in this tab, keeping the admin's
  // own token aside for Back to admin.
  const viewAsDemo = useCallback(async (kind) => {
    const data = await api('/demo/view-as', { method: 'POST', body: { view_as: kind } })
    if (!getAdminToken()) setAdminToken(getToken())
    setToken(data.access_token)
    setUser((await api('/auth/me')).user)
  }, [])

  const backToAdmin = useCallback(async () => {
    const admin = getAdminToken()
    setAdminToken(null)
    setToken(admin)
    // Swap users in one step: clearing first would bounce to the login page.
    try {
      setUser(admin ? (await api('/auth/me')).user : null)
    } catch {
      setToken(null)
      setUser(null)
    }
  }, [])

  // Guests fill in forms freely and sign in only when they submit (T-179):
  // `await requireAuth('Sign in to start your interview.')` is true once they
  // are signed in (at once if they already were), false if they close the box.
  const [gate, setGate] = useState(null)
  const gateRef = useRef(null)
  const userRef = useRef(null)
  userRef.current = user

  const closeGate = useCallback((result) => {
    gateRef.current?.resolve(result)
    gateRef.current = null
    setGate(null)
  }, [])

  const requireAuth = useCallback((reason = '') => {
    if (userRef.current) return Promise.resolve(true)
    return new Promise((resolve) => {
      gateRef.current?.resolve(false)
      gateRef.current = { reason, resolve }
      setGate(gateRef.current)
    })
  }, [])

  const handleAuth = useCallback(
    (data) => {
      setToken(data.access_token)
      setUser(data.user)
      userRef.current = data.user
      setNotice('')
      if (gateRef.current) closeGate(true)
    },
    [closeGate],
  )

  const login = useCallback(
    async (email, password) =>
      handleAuth(await api('/auth/login', { method: 'POST', body: { email, password } })),
    [handleAuth],
  )

  const signup = useCallback(
    async (name, email, password) =>
      handleAuth(
        await api('/auth/signup', { method: 'POST', body: { name, email, password } }),
      ),
    [handleAuth],
  )

  // Sign in with Google (T-156): a Google ID token for an InterVox session.
  const googleLogin = useCallback(
    async (credential) => handleAuth(await api('/auth/google', { method: 'POST', body: { credential } })),
    [handleAuth],
  )

  const logout = useCallback((message = '') => {
    setToken(null)
    setAdminToken(null)
    setUser(null)
    setNotice(typeof message === 'string' ? message : '')
  }, [])

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        login,
        signup,
        googleLogin,
        logout,
        notice,
        viewAsDemo,
        backToAdmin,
        requireAuth,
        refreshBilling,
      }}
    >
      {children}
      {gate && <SignInDialog reason={gate.reason} login={login} signup={signup} onCancel={() => closeGate(false)} />}
    </AuthContext.Provider>
  )
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  return useContext(AuthContext)
}
