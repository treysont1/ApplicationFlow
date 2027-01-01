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
      performance_metrics: {
        gmail_metadata_list_attempts: 1,
        gmail_metadata_list_duration_ms: 15,
        gmail_candidate_list_attempts: 1,
        gmail_candidate_list_duration_ms: 10,
        gmail_metadata_attempts: 3,
        gmail_metadata_duration_ms: 30,
        gmail_content_attempts: 0,
        gmail_content_duration_ms: 0,
        stored_metadata_lookup_calls: 1,
        stored_metadata_lookup_duration_ms: 2,
        stored_metadata_reuses: 2,
        candidate_messages_checked: 0,
        prefilter_matches: 0,
        prefilter_duration_ms: 0,
        classifier_runs: 1,
        classifier_duration_ms: 5500,
        classifier_inference_samples: 1,
        classifier_prompt_tokens: 1000,
        classifier_prompt_tokens_processed: 400,
        classifier_cached_prompt_tokens: 600,
        classifier_prompt_prefill_duration_ms: 2000,
        classifier_prompt_cache_build_duration_ms: 250,
        classifier_generation_tokens: 64,
        classifier_generation_duration_ms: 1600,
        classifier_peak_memory_mb_max: 3200,
        gmail_failed_attempts: 0,
        gmail_retries: 1,
        gmail_retry_sleep_ms: 500,
      },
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
    fireEvent.click(screen.getByText('Performance details'))
    expect(
      screen.getByText(
        /3 attempts · 30 ms · 1 SQLite lookup batch · 2 ms lookup time · 2 stored timestamps reused/,
      ),
    ).toBeTruthy()
    expect(
      screen.getByText(
        /Aggregate timings and counts only; message IDs and content are not recorded/,
      ),
    ).toBeTruthy()
    expect(
      screen.getByText(
        /1 run · 5\.5 s · 1 measured · 1000 prompt tokens \(400 processed, 600 cached\) in 2\.0 s prefill · 250 ms cache setup · 64 output tokens in 1\.6 s generation · max 3200 MB/,
      ),
    ).toBeTruthy()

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
