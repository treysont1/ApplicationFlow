import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import GmailSyncPanel from './GmailSyncPanel'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Gmail synchronization controls', () => {
  it('shows date-window coverage and requests cancellation', async () => {
    const syncRun = {
      requested_start_at: '2026-06-01T00:00:00+00:00',
      requested_end_at: '2026-12-01T00:00:00+00:00',
      status: 'running',
      phase: 'metadata',
      metadata_covered_through_at: '2026-08-01T00:00:00+00:00',
      classification_covered_through_at: null,
      current_window_start_at: '2026-08-01T00:00:00+00:00',
      current_window_end_at: '2026-08-08T00:00:00+00:00',
      cancel_requested: false,
      started_at: '2026-06-01T00:00:00+00:00',
      last_progress_at: '2026-08-01T00:00:00+00:00',
      finished_at: null,
      pages_processed: 4,
      messages_found: 1500,
      messages_inserted: 1450,
      messages_duplicate: 0,
      messages_skipped: 0,
      messages_failed: 0,
      error_categories: [],
    }
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/sync/status') {
          return jsonResponse({
            connection_status: 'connected',
            sync_run: syncRun,
          })
        }
        if (path === '/api/sync/cancel' && init?.method === 'POST') {
          return jsonResponse({
            sync_run: { ...syncRun, cancel_requested: true },
          })
        }
        throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<GmailSyncPanel onSyncCompleted={vi.fn()} />)

    expect(await screen.findByText('Message metadata')).toBeTruthy()
    const progress = screen.getByRole('progressbar', {
      name: 'Message metadata lookback coverage',
    })
    expect(Number(progress.getAttribute('value'))).toBeGreaterThan(0)
    expect(screen.getByText(/Working on/)).toBeTruthy()

    fireEvent.click(await screen.findByRole('button', { name: 'Cancel sync' }))

    expect(
      await screen.findByText(/Cancellation requested\. The current operation/),
    ).toBeTruthy()
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            String(input) === '/api/sync/cancel' && init?.method === 'POST',
        ),
      ).toBe(true)
    })
  })
})
