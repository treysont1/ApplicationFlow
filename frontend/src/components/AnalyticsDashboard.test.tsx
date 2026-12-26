import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { EVENT_TYPES } from './applicationTypes'
import AnalyticsDashboard from './AnalyticsDashboard'

vi.mock('./SankeyChart', () => ({
  default: () => null,
}))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function metric(numerator: number, denominator: number) {
  return {
    numerator,
    denominator,
    rate: denominator === 0 ? null : numerator / denominator,
  }
}

function analyticsResponse(
  overrides: Record<string, unknown> = {},
): Response {
  return jsonResponse({
    analytics: {
      application_count: 4,
      eventless_application_count: 1,
      metrics: {
        application_to_interview: metric(3, 4),
        interview_to_offer: metric(1, 3),
        application_to_offer: metric(1, 4),
        application_to_rejection: metric(1, 4),
      },
      sankey_paths: [
        {
          stages: ['application_received', 'interview_round_1'],
          application_count: 3,
          incomplete_count: 0,
          no_active_event_count: 0,
        },
        {
          stages: ['application_received'],
          application_count: 1,
          incomplete_count: 0,
          no_active_event_count: 1,
        },
      ],
      ...overrides,
    },
  })
}

function applicationListResponse(): Response {
  return jsonResponse({
    event_types: [...EVENT_TYPES],
    applications: [
      {
        id: 'application-1',
        company_id: 'company-1',
        company: 'Example Corp',
        role: 'Engineering Intern',
        internship_period: 'Summer 2027',
        is_incomplete: false,
        current_status: 'under_review',
        data_quality_issues: [],
        possible_matches: [],
        events: [],
      },
    ],
  })
}

function mockFetch(
  analytics: () => Promise<Response> = async () => analyticsResponse(),
) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.startsWith('/api/analytics')) {
      return analytics()
    }
    if (url === '/api/applications') {
      return Promise.resolve(applicationListResponse())
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('AnalyticsDashboard', () => {
  it('renders metrics and explains eventless application handling', async () => {
    mockFetch()

    render(<AnalyticsDashboard />)

    expect(await screen.findByText('75%')).toBeTruthy()
    expect(screen.getByText('3 of 4 applications')).toBeTruthy()
    expect(
      screen.getByText(
        /grouped under No Response, representing an application received without a later response/,
      ),
    ).toBeTruthy()
    expect(await screen.findByLabelText('Company')).toBeTruthy()
  })

  it('sends filters and the local timezone to the analytics API', async () => {
    const fetchMock = mockFetch()

    render(<AnalyticsDashboard />)
    await screen.findByRole('option', { name: 'Example Corp' })

    fireEvent.change(screen.getByLabelText('Application received from'), {
      target: { value: '2027-01-01' },
    })
    fireEvent.change(screen.getByLabelText('Through'), {
      target: { value: '2027-01-31' },
    })
    fireEvent.change(screen.getByLabelText('Company'), {
      target: { value: 'company-1' },
    })
    fireEvent.change(screen.getByLabelText('Current status'), {
      target: { value: 'under_review' },
    })
    fireEvent.click(screen.getByLabelText('In Sankey flows'))
    fireEvent.click(screen.getByLabelText('In metric denominators'))
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))

    await waitFor(() => {
      const analyticsRequest = fetchMock.mock.calls
        .map(([input]) => String(input))
        .find((url) =>
          url.startsWith('/api/analytics?') &&
          url.includes('start_date=2027-01-01'),
        )
      expect(analyticsRequest).toBeDefined()
      const query = new URLSearchParams(analyticsRequest?.split('?')[1])
      expect(query.get('start_date')).toBe('2027-01-01')
      expect(query.get('end_date')).toBe('2027-01-31')
      expect(query.get('company_id')).toBe('company-1')
      expect(query.get('current_status')).toBe('under_review')
      expect(query.get('timezone')).toBeTruthy()
      expect(query.get('include_eventless_in_sankey')).toBe('true')
      expect(query.get('include_eventless_in_metrics')).toBe('true')
    })
  })

  it('reports an empty funnel and retries failed analytics requests', async () => {
    let analyticsCalls = 0
    mockFetch(async () => {
      analyticsCalls += 1
      if (analyticsCalls === 1) {
        return jsonResponse({ message: 'Temporary analytics failure' }, 503)
      }
      return analyticsResponse({
        application_count: 0,
        eventless_application_count: 0,
        sankey_paths: [],
      })
    })

    render(<AnalyticsDashboard />)

    expect(await screen.findByText('Temporary analytics failure')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry analytics' }))
    expect(
      await screen.findByText(
        'No application progression data matches these filters.',
      ),
    ).toBeTruthy()
    expect(analyticsCalls).toBe(2)
  })

  it('rejects an invalid date range before requesting analytics', async () => {
    const fetchMock = mockFetch()

    render(<AnalyticsDashboard />)
    await screen.findByRole('option', { name: 'Example Corp' })
    fireEvent.change(screen.getByLabelText('Application received from'), {
      target: { value: '2027-02-01' },
    })
    fireEvent.change(screen.getByLabelText('Through'), {
      target: { value: '2027-01-01' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))

    expect(
      await screen.findByText(
        'The start date must not be after the end date.',
      ),
    ).toBeTruthy()
    const analyticsRequests = fetchMock.mock.calls.filter(([input]) =>
      String(input).startsWith('/api/analytics?'),
    )
    expect(analyticsRequests).toHaveLength(1)
  })
})
