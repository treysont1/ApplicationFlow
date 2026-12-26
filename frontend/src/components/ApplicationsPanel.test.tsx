import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ApplicationsPanel from './ApplicationsPanel'
import { EVENT_TYPES } from './applicationTypes'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function application(
  id: string,
  overrides: Record<string, unknown> = {},
) {
  return {
    id,
    company_id: 'company-1',
    company: 'Example Corp',
    role: 'Software Engineering Intern',
    internship_period: 'Summer 2027',
    is_incomplete: false,
    current_status: 'application_received',
    data_quality_issues: [],
    possible_matches: [],
    events: [
      {
        id: `event-${id}`,
        event_type: 'application_received',
        interview_round: null,
        occurred_at: '2026-12-01T00:00:00Z',
        event_action: 'record',
        origin: 'classification',
        supersedes_event_id: null,
        is_superseded: false,
      },
    ],
    ...overrides,
  }
}

function detail(value: ReturnType<typeof application>) {
  return {
    application: {
      ...value,
      emails: [
        {
          id: 'email-1',
          received_at: '2026-12-01T00:00:00Z',
          link_origin: 'classification',
        },
      ],
    },
  }
}

function applicationList(applications: ReturnType<typeof application>[]) {
  return { applications, event_types: [...EVENT_TYPES] }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('application history and grouping actions', () => {
  it('rejects an API event-type contract that differs from the frontend', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse({
          applications: [],
          event_types: EVENT_TYPES.slice(1),
        }),
      ),
    )

    render(<ApplicationsPanel />)

    expect(
      await screen.findByText(
        'The backend returned an unexpected application list.',
      ),
    ).toBeTruthy()
  })

  it('merges a user-selected fuzzy match into the current application', async () => {
    const target = application('application-1', {
      possible_matches: [
        {
          application_id: 'application-2',
          company: 'Example Technologies',
          role: 'Software Engineer Intern',
          internship_period: 'Summer 2027',
          similarity: 0.91,
        },
      ],
    })
    const duplicate = application('application-2', {
      company: 'Example Technologies',
      role: 'Software Engineer Intern',
    })
    let merged = false
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/applications') {
          return jsonResponse(
            applicationList(merged ? [target] : [target, duplicate]),
          )
        }
        if (path === '/api/applications/application-1') {
          return jsonResponse(detail(target))
        }
        if (
          path === '/api/applications/application-1/merge' &&
          init?.method === 'POST'
        ) {
          merged = true
          return jsonResponse(detail(target))
        }
        throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<ApplicationsPanel />)
    fireEvent.click(
      await screen.findByRole('button', {
        name: 'Merge into this application',
      }),
    )

    expect(
      screen.getByRole('alertdialog', { name: 'Confirm application merge' }),
    ).toBeTruthy()
    expect(
      screen.getByText(/source application record and identity will be removed/),
    ).toBeTruthy()
    expect(
      fetchMock.mock.calls.some(
        ([input, init]) =>
          String(input).endsWith('/merge') && init?.method === 'POST',
      ),
    ).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel merge' }))
    expect(
      screen.queryByRole('alertdialog', { name: 'Confirm application merge' }),
    ).toBeNull()
    expect(
      fetchMock.mock.calls.some(
        ([input, init]) =>
          String(input).endsWith('/merge') && init?.method === 'POST',
      ),
    ).toBe(false)
    fireEvent.click(
      screen.getByRole('button', { name: 'Merge into this application' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Confirm merge' }))

    await waitFor(() => {
      const mergeCall = fetchMock.mock.calls.find(
        ([input, init]) =>
          String(input).endsWith('/merge') && init?.method === 'POST',
      )
      expect(mergeCall).toBeDefined()
      expect(JSON.parse(String(mergeCall?.[1]?.body))).toEqual({
        source_application_id: 'application-2',
      })
    })
    expect(
      await screen.findByText(
        'Applications merged. Email and event history were retained.',
      ),
    ).toBeTruthy()
  })

  it('splits selected messages into a new application', async () => {
    const source = application('application-1')
    const split = application('application-2', {
      role: 'Data Engineering Intern',
      current_status: 'application_received',
    })
    let splitCreated = false
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/applications') {
          return jsonResponse(
            applicationList(splitCreated ? [split] : [source]),
          )
        }
        if (
          path === '/api/applications/application-1' ||
          path === '/api/applications/application-2'
        ) {
          return jsonResponse(detail(path.endsWith('application-2') ? split : source))
        }
        if (
          path === '/api/applications/application-1/split' &&
          init?.method === 'POST'
        ) {
          splitCreated = true
          return jsonResponse(detail(split))
        }
        throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<ApplicationsPanel />)
    await screen.findByRole('heading', { name: /Example Corp/ })
    fireEvent.change(
      screen.getByLabelText(/Action for message received/),
      { target: { value: 'move' } },
    )
    fireEvent.change(screen.getByLabelText('Role (optional for incomplete applications)'), {
      target: { value: 'Data Engineering Intern' },
    })
    fireEvent.change(screen.getByLabelText('Internship period (optional)'), {
      target: { value: 'Summer 2027' },
    })
    fireEvent.click(
      screen.getByRole('button', {
        name: 'Create application from selected messages',
      }),
    )

    await waitFor(() => {
      const splitCall = fetchMock.mock.calls.find(
        ([input, init]) =>
          String(input).endsWith('/split') && init?.method === 'POST',
      )
      expect(splitCall).toBeDefined()
      expect(JSON.parse(String(splitCall?.[1]?.body))).toEqual({
        company: 'Example Corp',
        role: 'Data Engineering Intern',
        internship_period: 'Summer 2027',
        move_email_ids: ['email-1'],
        shared_email_ids: [],
      })
    })
    expect(
      await screen.findByRole('heading', { name: /Example Corp · Data Engineering Intern/ }),
    ).toBeTruthy()
  })

  it('records an event correction as a replacement instead of overwriting history', async () => {
    const original = application('application-1')
    const corrected = application('application-1', {
      current_status: 'under_review',
      events: [
        {
          ...original.events[0],
          is_superseded: true,
        },
        {
          id: 'event-replacement',
          event_type: 'under_review',
          interview_round: null,
          occurred_at: '2026-12-02T00:00:00Z',
          event_action: 'record',
          origin: 'manual',
          supersedes_event_id: 'event-application-1',
          is_superseded: false,
        },
      ],
    })
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path === '/api/applications') {
          return jsonResponse(applicationList([original]))
        }
        if (path === '/api/applications/application-1') {
          return jsonResponse(detail(original))
        }
        if (
          path.endsWith('/event-application-1/correction') &&
          init?.method === 'PUT'
        ) {
          return jsonResponse(detail(corrected))
        }
        throw new Error(`Unexpected request: ${path}`)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<ApplicationsPanel />)
    await screen.findByRole('heading', { name: /Example Corp/ })
    fireEvent.change(await screen.findByLabelText('Event'), {
      target: { value: 'under_review' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save replacement' }))

    await waitFor(() => {
      const correctionCall = fetchMock.mock.calls.find(
        ([input, init]) =>
          String(input).endsWith('/correction') && init?.method === 'PUT',
      )
      expect(correctionCall).toBeDefined()
      expect(JSON.parse(String(correctionCall?.[1]?.body))).toMatchObject({
        action: 'replace',
        event_type: 'under_review',
        interview_round: null,
      })
    })
    expect(
      await screen.findByText('Correction saved as a replacement event.'),
    ).toBeTruthy()
  })
})
