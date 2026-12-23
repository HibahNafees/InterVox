import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { AuthProvider } from '../lib/auth'
import { SUPPORT_EMAIL, withSupport } from '../lib/support'

// The support address across the website (T-224).

const ADA = { id: 1, name: 'Ada', email: 'ada@example.com' }

function stub(routes = {}) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url, opts = {}) => {
      const [status, body] = routes[`${opts.method || 'GET'} ${url}`] ?? [404, { error: 'Not found' }]
      return { ok: status < 400, status, json: async () => body }
    }),
  )
}

function renderAt(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  )
}

function expectMailto(area) {
  expect(within(area).getByRole('link', { name: SUPPORT_EMAIL })).toHaveAttribute('href', `mailto:${SUPPORT_EMAIL}`)
}

async function logIn() {
  await userEvent.type(screen.getByLabelText('Email'), 'ada@example.com')
  await userEvent.type(screen.getByLabelText('Password'), 'correct-horse')
  await userEvent.click(screen.getByRole('button', { name: 'Log in' }))
  return screen.findByRole('alert')
}

beforeEach(() => {
  localStorage.clear()
  stub()
})
afterEach(() => vi.unstubAllGlobals())

describe('support footer', () => {
  it.each(['/', '/setup', '/pricing', '/login', '/signup', '/decode', '/shared/abc'])(
    'shows the support link on %s',
    async (path) => {
      renderAt(path)
      const footer = await screen.findByRole('contentinfo')
      expect(footer).toHaveTextContent(`Questions? Email ${SUPPORT_EMAIL}`)
      expectMailto(footer)
    },
  )
})

describe('support on pages and errors', () => {
  it.each(['/account', '/pricing', '/billing/success'])('%s has its own support link', async (path) => {
    localStorage.setItem('mi_token', 'tok')
    stub({ 'GET /api/auth/me': [200, { user: ADA }] })
    renderAt(path)
    const main = await screen.findByRole('main')
    expect(await within(main).findByRole('link', { name: SUPPORT_EMAIL })).toHaveAttribute(
      'href',
      `mailto:${SUPPORT_EMAIL}`,
    )
  })

  it('a server failure links to support', async () => {
    stub({ 'POST /api/auth/login': [500, { error: 'Something went wrong on our side; please try again' }] })
    renderAt('/login')
    const alert = await logIn()
    expect(alert).toHaveTextContent(`please try again, or email ${SUPPORT_EMAIL}.`)
    expectMailto(alert)
  })

  it('no connection links to support', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))
    renderAt('/login')
    const alert = await logIn()
    expect(alert).toHaveTextContent('Cannot reach InterVox')
    expectMailto(alert)
  })

  it('a mistake the user can fix does not mention support', async () => {
    stub({ 'POST /api/auth/login': [401, { error: 'Incorrect email or password' }] })
    renderAt('/login')
    expect((await logIn()).textContent).toBe('Incorrect email or password')
  })

  it('words the hint to fit the message', () => {
    expect(withSupport('Something went wrong. Try again.')).toBe(
      `Something went wrong. Try again, or email ${SUPPORT_EMAIL}.`,
    )
    expect(withSupport('The AI service is out of credit')).toBe(
      `The AI service is out of credit. If this keeps happening, email ${SUPPORT_EMAIL}.`,
    )
  })
})
