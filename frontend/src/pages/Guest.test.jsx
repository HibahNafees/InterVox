import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { AuthProvider } from '../lib/auth'

// T-179: guests see the site and fill in forms; they sign in when they submit.

const RESUME = 'Ada Lovelace. Backend engineer, five years of Python and MySQL at Acme. '.repeat(2)
const JD = 'Backend Engineer at Initech. Build APIs in Python, own MySQL schemas, mentor juniors. '.repeat(2)
const USER = { id: 1, name: 'Ada Lovelace', email: 'ada@example.com' }

function respond(routes) {
  const calls = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url, opts = {}) => {
      const key = `${opts.method || 'GET'} ${url}`
      calls.push({ key, opts })
      const hit = routes[key]
      if (!hit) throw new Error(`unexpected ${key}`)
      const [status, body] = typeof hit === 'function' ? hit(opts) : hit
      return { ok: status < 400, status, json: async () => body }
    }),
  )
  return calls
}

function renderAt(path) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  )
}

async function paste(field, text) {
  await userEvent.click(field)
  await userEvent.paste(text)
}

afterEach(() => vi.unstubAllGlobals())

describe('guests', () => {
  it('see the home page without signing in', async () => {
    const calls = respond({})
    renderAt('/')
    expect(await screen.findByRole('heading', { name: /Practice the interview before the interview/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Log in' })).toHaveAttribute('href', '/login')
    expect(screen.getByRole('link', { name: 'Home' })).toBeInTheDocument()
    expect(calls).toEqual([])
  })

  it('still need to sign in for their own pages', async () => {
    respond({})
    renderAt('/account')
    expect(await screen.findByRole('heading', { name: 'Log in' })).toBeInTheDocument()
  })

  it('set up a whole interview and sign in only when they start it', async () => {
    const calls = respond({
      'POST /api/auth/signup': [201, { access_token: 'tok', user: USER }],
      'POST /api/documents': (opts) => {
        const kind = JSON.parse(opts.body).kind
        return [201, { document: { id: kind === 'resume' ? 11 : 12, kind } }]
      },
      'POST /api/sessions': [201, { session: { id: 7 } }],
    })
    renderAt('/setup')
    await paste(await screen.findByLabelText('Paste your résumé'), RESUME)
    await userEvent.click(screen.getAllByRole('button', { name: 'Use this text' })[0])
    await paste(screen.getByLabelText('Paste job description'), JD)
    await userEvent.click(screen.getByRole('button', { name: 'Use this text' }))
    expect(screen.getAllByText('✓ Ready')).toHaveLength(2)
    await userEvent.click(screen.getByRole('radio', { name: '30 min' }))
    await userEvent.click(screen.getByRole('radio', { name: 'Senior' }))
    // Nothing has been sent yet.
    expect(calls).toEqual([])

    await userEvent.click(screen.getByRole('button', { name: 'Build my interview plan' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Sign in to start your interview/)).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Name'), 'Ada Lovelace')
    await userEvent.type(within(dialog).getByLabelText('Email'), 'ada@example.com')
    await userEvent.type(within(dialog).getByLabelText('Password (8+ characters)'), 'correct horse')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Sign up and continue' }))

    await vi.waitFor(() => expect(calls.some((c) => c.key === 'POST /api/sessions')).toBe(true))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    const docs = calls.filter((c) => c.key === 'POST /api/documents').map((c) => JSON.parse(c.opts.body))
    expect(docs).toEqual([
      { kind: 'resume', text: RESUME },
      { kind: 'job_description', text: JD },
    ])
    const session = calls.find((c) => c.key === 'POST /api/sessions')
    expect(session.opts.headers.Authorization).toBe('Bearer tok')
    expect(JSON.parse(session.opts.body)).toMatchObject({
      resume_id: 11,
      jd_id: 12,
      duration_min: 30,
      difficulty: 'senior',
      focus: 'mixed',
    })
    // The job description is never read (a Fire call) before they sign in.
    expect(calls.some((c) => c.key.includes('/analysis'))).toBe(false)
  })

  it('keep everything when they close the sign-in box', async () => {
    const calls = respond({})
    renderAt('/setup')
    await paste(await screen.findByLabelText('Paste your résumé'), RESUME)
    await userEvent.click(screen.getAllByRole('button', { name: 'Use this text' })[0])
    await paste(screen.getByLabelText('Paste job description'), JD)
    await userEvent.click(screen.getByRole('button', { name: 'Use this text' }))
    await userEvent.click(screen.getByRole('button', { name: 'Build my interview plan' }))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Not now' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getAllByText('✓ Ready')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Build my interview plan' })).toBeEnabled()
    // Only the sign-in box asking whether Google sign-in is on.
    expect(calls.map((c) => c.key)).toEqual(['GET /api/auth/providers'])
  })

  it('get one free decode, then sign in for the next', async () => {
    const decode = { share_token: 'abc', role_title: 'Backend Engineer', summary: 'S', priorities: [], green_flags: [], red_flags: [], likely_questions: [], competencies: [], signals: [] }
    const calls = respond({
      'POST /api/decoder': [200, { decode }],
      'POST /api/auth/login': [200, { access_token: 'tok', user: USER }],
      'GET /api/decoder/saved': [200, { saved: [] }],
    })
    renderAt('/decoder')
    await paste(await screen.findByLabelText('Job description'), JD.repeat(2))
    await userEvent.click(screen.getByRole('button', { name: 'Decode this job' }))
    expect(await screen.findByText('Interpretation, not fact.')).toBeInTheDocument()
    expect(calls.filter((c) => c.key === 'POST /api/decoder')).toHaveLength(1)
    expect(screen.getByText(/You've had your free decode/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Decode this job' }))
    const dialog = await screen.findByRole('dialog')
    expect(calls.filter((c) => c.key === 'POST /api/decoder')).toHaveLength(1)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Log in' }))
    await userEvent.type(within(dialog).getByLabelText('Email'), 'ada@example.com')
    await userEvent.type(within(dialog).getByLabelText('Password'), 'correct horse')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Log in and continue' }))
    await vi.waitFor(() => expect(calls.filter((c) => c.key === 'POST /api/decoder')).toHaveLength(2))
    expect(calls.filter((c) => c.key === 'POST /api/decoder')[1].opts.headers.Authorization).toBe('Bearer tok')
  })
})
