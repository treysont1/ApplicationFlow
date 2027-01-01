import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { EVENT_TYPES } from './components/applicationTypes'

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
      if (String(input).startsWith('/api/analytics')) {
        return Promise.resolve(
          jsonResponse({ error: 'authentication_required' }, 401),
        )
      }
      if (String(input) === '/api/classifications/review') {
        return Promise.resolve(
          jsonResponse({ error: 'authentication_required' }, 401),
        )
      }
      if (String(input) === '/api/applications') {
        return Promise.resolve(
          jsonResponse({ error: 'authentication_required' }, 401),
        )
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

describe('sync and review integration', () => {
  it('refreshes pending classifications after Gmail synchronization completes', async () => {
    let syncCompleted = false
    let reviewQueueRequests = 0
    let classificationReviewed = false
    let applicationRequests = 0
    const syncedClassification = {
      id: 'classification-after-sync',
      email_id: 'email-after-sync',
      received_at: '2026-12-01T00:00:00Z',
      ai_result: {
        is_recruiting_related: true,
        company: 'Synced Corp',
        role: 'Software Engineering Intern',
        internship_period: 'Summer 2027',
        event_type: 'application_received',
        interview_round: null,
        confidence: 0.91,
      },
      human_correction: null,
      current_result: {
        is_recruiting_related: true,
        company: 'Synced Corp',
        role: 'Software Engineering Intern',
        internship_period: 'Summer 2027',
        event_type: 'application_received',
        interview_round: null,
        confidence: 0.91,
      },
      review_status: 'review_required',
      review_reasons: ['human_review_required'],
    }
    const syncRun = {
      requested_start_at: '2026-06-01T00:00:00Z',
      requested_end_at: '2026-12-01T00:00:00Z',
      status: 'completed',
      phase: 'completed',
      metadata_covered_through_at: '2026-12-01T00:00:00Z',
      classification_covered_through_at: '2026-12-01T00:00:00Z',
      current_window_start_at: null,
      current_window_end_at: null,
      cancel_requested: false,
      started_at: '2026-12-01T00:00:00Z',
      last_progress_at: '2026-12-01T00:00:00Z',
      finished_at: '2026-12-01T00:00:01Z',
      pages_processed: 1,
      messages_found: 1,
      messages_inserted: 1,
      messages_duplicate: 0,
      messages_skipped: 0,
      messages_failed: 0,
      error_categories: [],
      performance_metrics: {
        gmail_metadata_list_attempts: 0,
        gmail_metadata_list_duration_ms: 0,
        gmail_candidate_list_attempts: 0,
        gmail_candidate_list_duration_ms: 0,
        gmail_metadata_attempts: 0,
        gmail_metadata_duration_ms: 0,
        gmail_content_attempts: 0,
        gmail_content_duration_ms: 0,
        stored_metadata_lookup_calls: 0,
        stored_metadata_lookup_duration_ms: 0,
        stored_metadata_reuses: 0,
        candidate_messages_checked: 0,
        prefilter_matches: 0,
        prefilter_duration_ms: 0,
        classifier_runs: 0,
        classifier_duration_ms: 0,
        classifier_inference_samples: 0,
        classifier_prompt_tokens: 0,
        classifier_prompt_tokens_processed: 0,
        classifier_cached_prompt_tokens: 0,
        classifier_prompt_prefill_duration_ms: 0,
        classifier_prompt_cache_build_duration_ms: 0,
        classifier_generation_tokens: 0,
        classifier_generation_duration_ms: 0,
        classifier_peak_memory_mb_max: 0,
        gmail_failed_attempts: 0,
        gmail_retries: 0,
        gmail_retry_sleep_ms: 0,
      },
    }
    const application = {
      id: 'application-after-review',
      company_id: 'company-after-review',
      company: 'Synced Corp',
      role: 'Software Engineering Intern',
      internship_period: 'Summer 2027',
      is_incomplete: false,
      current_status: 'application_received',
      data_quality_issues: [],
      possible_matches: [],
      events: [
        {
          id: 'event-after-review',
          event_type: 'application_received',
          interview_round: null,
          occurred_at: '2026-12-01T00:00:00Z',
          event_action: 'record',
          origin: 'classification',
          supersedes_event_id: null,
          is_superseded: false,
        },
      ],
    }
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/health') {
          return jsonResponse({ status: 'ok' })
        }
        if (path === '/api/sync/status') {
          return jsonResponse({
            connection_status: 'connected',
            sync_run: null,
          })
        }
        if (path.startsWith('/api/analytics')) {
          return jsonResponse({
            analytics: {
              application_count: 0,
              eventless_application_count: 0,
              metrics: {
                application_to_interview: {
                  numerator: 0,
                  denominator: 0,
                  rate: null,
                },
                interview_to_offer: {
                  numerator: 0,
                  denominator: 0,
                  rate: null,
                },
                application_to_offer: {
                  numerator: 0,
                  denominator: 0,
                  rate: null,
                },
                application_to_rejection: {
                  numerator: 0,
                  denominator: 0,
                  rate: null,
                },
              },
              sankey_paths: [],
            },
          })
        }
        if (path === '/api/classifications/review') {
          reviewQueueRequests += 1
          return jsonResponse({
            classifications:
              syncCompleted && !classificationReviewed
                ? [syncedClassification]
                : [],
          })
        }
        if (path === '/api/applications') {
          applicationRequests += 1
          return jsonResponse({
            applications: classificationReviewed ? [application] : [],
            event_types: [...EVENT_TYPES],
          })
        }
        if (path === `/api/applications/${application.id}`) {
          return jsonResponse({
            application: {
              ...application,
              emails: [
                {
                  id: 'email-after-sync',
                  received_at: '2026-12-01T00:00:00Z',
                  link_origin: 'classification',
                },
              ],
            },
          })
        }
        if (path === '/api/sync' && init?.method === 'POST') {
          syncCompleted = true
          return jsonResponse({ sync_run: syncRun })
        }
        if (
          path.endsWith('/correction') &&
          init?.method === 'PUT'
        ) {
          classificationReviewed = true
          return jsonResponse({
            classification: { review_status: 'corrected' },
          })
        }
        if (path.endsWith('/preview')) {
          return jsonResponse({
            preview: {
              sender: 'Recruiting <jobs@example.com>',
              subject: 'Application update',
              body_text: 'Your application has been received.',
              received_at: '2026-12-01T00:00:00Z',
            },
          })
        }
        return Promise.reject(new Error(`Unexpected request: ${path}`))
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    expect(
      await screen.findByText('No classifications require review.'),
    ).toBeTruthy()
    fireEvent.click(await screen.findByRole('button', { name: 'Sync Gmail' }))

    expect(await screen.findByText('Synced Corp')).toBeTruthy()
    expect(reviewQueueRequests).toBe(2)
    await waitFor(() => {
      expect(
        (screen.getByLabelText('Recruiting event') as HTMLSelectElement).value,
      ).toBe('application_received')
    })
    fireEvent.click(
      screen.getByRole('button', { name: 'Confirm / save correction' }),
    )
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            String(input).endsWith('/correction') &&
            init?.method === 'PUT',
        ),
      ).toBe(true)
    })
    expect(await screen.findAllByText('Application Received')).not.toHaveLength(0)
    expect(applicationRequests).toBe(6)
  })
})
