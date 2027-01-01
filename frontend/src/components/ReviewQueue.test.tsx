import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ReviewQueue from './ReviewQueue'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function reviewItem(overrides: Record<string, unknown> = {}) {
  const result = {
    is_recruiting_related: true,
    company: 'Example Corp',
    role: null,
    internship_period: 'Summer 2027',
    event_type: 'application_received',
    interview_round: null,
    confidence: 0.72,
  }
  return {
    id: 'classification-1',
    email_id: 'email-1',
    received_at: '2026-12-01T00:00:00Z',
    ai_result: result,
    human_correction: null,
    current_result: result,
    review_status: 'review_required',
    review_reasons: ['role_missing', 'confidence_below_threshold'],
    ...overrides,
  }
}

function previewResponse() {
  return jsonResponse({
    preview: {
      sender: 'Recruiting <jobs@example.com>',
      subject: 'Application update',
      body_text: 'Your application is under review.',
      received_at: '2026-12-01T00:00:00Z',
    },
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('classification review flow', () => {
  it('explains why conflicting internship periods need review', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === '/api/classifications/review') {
        return jsonResponse({
          classifications: [
            reviewItem({
              review_reasons: ['conflicting_internship_periods'],
            }),
          ],
        })
      }
      if (String(input).endsWith('/preview')) {
        return previewResponse()
      }
      throw new Error(`Unexpected request: ${String(input)}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<ReviewQueue />)

    expect(
      await screen.findByText(
        'Conflicting internship periods require review.',
      ),
    ).toBeTruthy()
  })

  it('previews a message and saves a human correction to remove it from the queue', async () => {
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/classifications/review') {
          return jsonResponse({ classifications: [reviewItem()] })
        }
        if (path.endsWith('/preview')) {
          return previewResponse()
        }
        if (path.endsWith('/correction') && init?.method === 'PUT') {
          return jsonResponse({
            classification: { review_status: 'corrected' },
          })
        }
        throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<ReviewQueue />)

    expect(
      await screen.findByText('Your application is under review.'),
    ).toBeTruthy()
    expect(screen.getByText('Recruiting <jobs@example.com>')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Role'), {
      target: { value: 'Platform Engineering Intern' },
    })
    fireEvent.click(
      screen.getByRole('button', { name: 'Confirm / save correction' }),
    )

    await waitFor(() => {
      const correctionCall = fetchMock.mock.calls.find(([input, init]) => {
        return (
          String(input).endsWith('/correction') && init?.method === 'PUT'
        )
      })
      expect(correctionCall).toBeDefined()
      expect(JSON.parse(String(correctionCall?.[1]?.body))).toEqual({
        correction: {
          is_recruiting_related: true,
          company: 'Example Corp',
          role: 'Platform Engineering Intern',
          internship_period: 'Summer 2027',
          event_type: 'application_received',
          interview_round: null,
        },
      })
    })
    expect(
      await screen.findByText('No classifications require review.'),
    ).toBeTruthy()
    expect(
      screen.getByText('Review saved. Your correction is now authoritative.'),
    ).toBeTruthy()
  })

  it('allows a user to confirm that a message is not recruiting-related', async () => {
    const nonRecruitingResult = {
      is_recruiting_related: false,
      company: null,
      role: null,
      internship_period: null,
      event_type: null,
      interview_round: null,
      confidence: 0.91,
    }
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/classifications/review') {
          return jsonResponse({
            classifications: [
              reviewItem({
                ai_result: nonRecruitingResult,
                current_result: nonRecruitingResult,
                review_reasons: ['human_review_required'],
              }),
            ],
          })
        }
        if (path.endsWith('/preview')) {
          return previewResponse()
        }
        if (path.endsWith('/correction') && init?.method === 'PUT') {
          return jsonResponse({
            classification: { review_status: 'corrected' },
          })
        }
        throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<ReviewQueue />)
    await screen.findByText('Your application is under review.')

    fireEvent.click(
      await screen.findByRole('button', {
        name: 'Confirm as not recruiting',
      }),
    )

    await waitFor(() => {
      const correctionCall = fetchMock.mock.calls.find(([input, init]) => {
        return (
          String(input).endsWith('/correction') && init?.method === 'PUT'
        )
      })
      expect(correctionCall).toBeDefined()
      expect(JSON.parse(String(correctionCall?.[1]?.body))).toEqual({
        correction: {
          is_recruiting_related: false,
          company: null,
          role: null,
          internship_period: null,
          event_type: null,
          interview_round: null,
        },
      })
    })
    expect(
      await screen.findByText('No classifications require review.'),
    ).toBeTruthy()
  })

  it('allows an explicit provisional application when role or period is missing', async () => {
    const incompleteResult = {
      ...reviewItem().current_result,
      role: null,
    }
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/classifications/review') {
          return jsonResponse({
            classifications: [
              reviewItem({
                ai_result: incompleteResult,
                current_result: incompleteResult,
                review_reasons: ['role_missing'],
              }),
            ],
          })
        }
        if (path.endsWith('/preview')) {
          return previewResponse()
        }
        if (path.endsWith('/correction') && init?.method === 'PUT') {
          return jsonResponse({
            classification: { review_status: 'corrected' },
          })
        }
        throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<ReviewQueue />)
    await screen.findByText('Your application is under review.')
    fireEvent.click(
      screen.getByRole('button', { name: 'Confirm incomplete application' }),
    )

    await waitFor(() => {
      const correctionCall = fetchMock.mock.calls.find(
        ([input, init]) =>
          String(input).endsWith('/correction') && init?.method === 'PUT',
      )
      expect(correctionCall).toBeDefined()
      expect(JSON.parse(String(correctionCall?.[1]?.body))).toEqual({
        correction: {
          is_recruiting_related: true,
          company: 'Example Corp',
          role: null,
          internship_period: 'Summer 2027',
          event_type: 'application_received',
          interview_round: null,
        },
        confirm_incomplete: true,
      })
    })
  })

  it('clears an interview round when confirming a non-interview event', async () => {
    const invalidResult = {
      ...reviewItem().current_result,
      event_type: 'under_review',
      interview_round: 2,
    }
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/classifications/review') {
          return jsonResponse({
            classifications: [
              reviewItem({
                ai_result: invalidResult,
                current_result: invalidResult,
                review_reasons: ['interview_round_not_applicable'],
              }),
            ],
          })
        }
        if (path.endsWith('/preview')) {
          return previewResponse()
        }
        if (path.endsWith('/correction') && init?.method === 'PUT') {
          return jsonResponse({
            classification: { review_status: 'corrected' },
          })
        }
        throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<ReviewQueue />)
    await screen.findByText('Your application is under review.')
    fireEvent.change(await screen.findByLabelText('Role'), {
      target: { value: 'Software Engineering Intern' },
    })
    fireEvent.click(
      screen.getByRole('button', { name: 'Confirm / save correction' }),
    )

    await waitFor(() => {
      const correctionCall = fetchMock.mock.calls.find(([input, init]) => {
        return (
          String(input).endsWith('/correction') && init?.method === 'PUT'
        )
      })
      expect(correctionCall).toBeDefined()
      expect(JSON.parse(String(correctionCall?.[1]?.body))).toMatchObject({
        correction: {
          event_type: 'under_review',
          interview_round: null,
        },
      })
    })
  })

  it('shows an explicit error when Gmail no longer has the message', async () => {
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input)
      if (path === '/api/classifications/review') {
        return jsonResponse({ classifications: [reviewItem()] })
      }
      if (path.endsWith('/preview')) {
        return jsonResponse(
          {
            error: 'gmail_message_not_found',
            message: 'This message is no longer available in Gmail.',
          },
          404,
        )
      }
      if (path.endsWith('/correction') && init?.method === 'PUT') {
        return jsonResponse({
          classification: { review_status: 'corrected' },
        })
      }
      throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<ReviewQueue />)

    expect(
      await screen.findByText('This message is no longer available in Gmail.'),
    ).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Role'), {
      target: { value: 'Software Engineering Intern' },
    })
    const submit = screen.getByRole('button', {
      name: 'Confirm / save correction',
    })
    expect((submit as HTMLButtonElement).disabled).toBe(true)

    fireEvent.click(
      screen.getByRole('button', {
        name: 'Proceed without message preview',
      }),
    )
    expect(
      await screen.findByText(
        'You chose to proceed without the original message.',
      ),
    ).toBeTruthy()
    const noEvidenceSubmit = screen.getByRole('button', {
      name: 'Save without preview',
    })
    expect((noEvidenceSubmit as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(noEvidenceSubmit)

    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            String(input).endsWith('/correction') &&
            init?.method === 'PUT',
        ),
      ).toBe(true)
    })
  })
})
