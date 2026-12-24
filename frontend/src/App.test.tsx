import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function mockFetch(
  healthRequest: (
    signal: AbortSignal | null | undefined,
  ) => Promise<Response>,
) {
  const fetchMock = vi.fn(
    (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      if (String(input) === '/api/health') {
        return healthRequest(init?.signal)
      }
      if (String(input) === '/api/sync/status') {
        return Promise.resolve(new Response(null, { status: 401 }))
      }
      return Promise.reject(new Error(`Unexpected request: ${String(input)}`))
    },
  )

  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function healthStatus(): HTMLElement {
  return within(
    screen.getByRole('region', { name: 'Backend connection' }),
  ).getByRole('status')
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('backend health indicator', () => {
  it('shows loading until a successful health response arrives', async () => {
    let resolveHealth!: (response: Response) => void
    const healthResponse = new Promise<Response>((resolve) => {
      resolveHealth = resolve
    })
    mockFetch(() => healthResponse)

    render(<App />)

    expect(healthStatus().textContent).toBe('Checking…')

    await act(async () => {
      resolveHealth(jsonResponse({ status: 'ok' }))
    })

    expect(healthStatus().textContent).toBe('Connected')
  })

  it('shows the HTTP status when the health request fails', async () => {
    mockFetch(async () => jsonResponse({ error: 'unavailable' }, 503))

    render(<App />)

    expect(
      await within(
        screen.getByRole('region', { name: 'Backend connection' }),
      ).findByText('Backend returned HTTP 503'),
    ).toBeTruthy()
  })

  it('shows an error when the health response is malformed', async () => {
    mockFetch(async () => jsonResponse({ status: 'healthy' }))

    render(<App />)

    expect(
      await within(
        screen.getByRole('region', { name: 'Backend connection' }),
      ).findByText('Backend returned an unexpected health response'),
    ).toBeTruthy()
  })

  it('shows a network error when the health request rejects', async () => {
    mockFetch(async () => {
      throw new TypeError('Network unavailable')
    })

    render(<App />)

    expect(
      await within(
        screen.getByRole('region', { name: 'Backend connection' }),
      ).findByText('Network unavailable'),
    ).toBeTruthy()
  })

  it('aborts the health request when the app unmounts', async () => {
    let requestSignal: AbortSignal | null | undefined
    mockFetch(
      (signal) =>
        new Promise<Response>((_resolve, reject) => {
          requestSignal = signal
          signal?.addEventListener(
            'abort',
            () => reject(new DOMException('Request aborted', 'AbortError')),
            { once: true },
          )
        }),
    )

    const { unmount } = render(<App />)
    await waitFor(() => expect(requestSignal).toBeDefined())

    await act(async () => {
      unmount()
    })

    expect(requestSignal?.aborted).toBe(true)
  })
})
