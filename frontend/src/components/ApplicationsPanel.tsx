import { useEffect, useState } from 'react'
import './ApplicationsPanel.css'
import ApplicationEventHistory from './ApplicationEventHistory'
import ApplicationManagement from './ApplicationManagement'
import {
  EVENT_TYPES,
  formatEvent,
  isApplicationDetail,
  isApplicationList,
  localDateTime,
} from './applicationTypes'
import type {
  Application,
  ApplicationEvent,
  EmailMode,
  EventDraft,
  EventType,
} from './applicationTypes'

type LoadState =
  | { kind: 'loading' }
  | { kind: 'unauthenticated' }
  | { kind: 'error'; message: string }
  | {
      kind: 'loaded'
      applications: Application[]
      eventTypes: EventType[]
    }

type DetailState =
  | { kind: 'idle' }
  | { kind: 'loading'; applicationId: string }
  | { kind: 'error'; applicationId: string; message: string }
  | { kind: 'loaded'; application: Application }

type ApplicationsPanelProps = {
  refreshKey?: number
}

function applicationLabel(application: Application | undefined): string {
  if (application === undefined) {
    return 'the selected application'
  }
  return [
    application.company,
    application.role ?? 'Role unknown',
    application.internship_period ?? 'Period unknown',
  ].join(' · ')
}

function errorMessage(body: unknown, fallback: string): string {
  return typeof body === 'object' &&
    body !== null &&
    'message' in body &&
    typeof body.message === 'string'
    ? body.message
    : fallback
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    throw new Error('The backend returned an invalid response.')
  }
}

function apiError(body: unknown, fallback: string): string {
  return errorMessage(body, fallback)
}

export default function ApplicationsPanel({
  refreshKey = 0,
}: ApplicationsPanelProps) {
  const [loadState, setLoadState] = useState<LoadState>({ kind: 'loading' })
  const [detailState, setDetailState] = useState<DetailState>({ kind: 'idle' })
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [mergeSourceId, setMergeSourceId] = useState('')
  const [pendingMerge, setPendingMerge] = useState<{
    targetId: string
    sourceId: string
  } | null>(null)
  const [emailModes, setEmailModes] = useState<Record<string, EmailMode>>({})
  const [splitCompany, setSplitCompany] = useState('')
  const [splitRole, setSplitRole] = useState('')
  const [splitPeriod, setSplitPeriod] = useState('')
  const [eventDrafts, setEventDrafts] = useState<Record<string, EventDraft>>({})

  useEffect(() => {
    const controller = new AbortController()
    async function loadApplications() {
      setLoadState((current) =>
        current.kind === 'loaded' ? current : { kind: 'loading' },
      )
      try {
        const response = await fetch('/api/applications', {
          cache: 'no-store',
          signal: controller.signal,
        })
        if (response.status === 401) {
          setLoadState({ kind: 'unauthenticated' })
          return
        }
        const body: unknown = await readJson(response)
        if (!response.ok) {
          setLoadState({
            kind: 'error',
            message: apiError(body, 'Applications could not be loaded.'),
          })
          return
        }
        if (!isApplicationList(body)) {
          throw new Error('The backend returned an unexpected application list.')
        }
        setLoadState({
          kind: 'loaded',
          applications: body.applications,
          eventTypes: body.event_types,
        })
        setSelectedId((current) =>
          current !== null &&
          body.applications.some((application) => application.id === current)
            ? current
            : body.applications[0]?.id ?? null,
        )
      } catch (caught) {
        if (controller.signal.aborted) {
          return
        }
        setLoadState({
          kind: 'error',
          message:
            caught instanceof Error
              ? caught.message
              : 'Applications could not be loaded.',
        })
      }
    }
    void loadApplications()
    return () => controller.abort()
  }, [refreshKey, reloadKey])

  const applications =
    loadState.kind === 'loaded' ? loadState.applications : []
  const eventTypes =
    loadState.kind === 'loaded' ? loadState.eventTypes : [...EVENT_TYPES]

  useEffect(() => {
    if (selectedId === null) {
      setDetailState({ kind: 'idle' })
      return
    }
    const applicationId = selectedId
    const controller = new AbortController()
    setDetailState({ kind: 'loading', applicationId })
    async function loadDetail() {
      try {
        const response = await fetch(`/api/applications/${applicationId}`, {
          cache: 'no-store',
          signal: controller.signal,
        })
        if (response.status === 401) {
          setDetailState({
            kind: 'error',
            applicationId,
            message: 'Sign in to view application details.',
          })
          return
        }
        const body: unknown = await readJson(response)
        if (!response.ok) {
          setDetailState({
            kind: 'error',
            applicationId,
            message: apiError(body, 'Application details could not be loaded.'),
          })
          return
        }
        if (!isApplicationDetail(body)) {
          throw new Error('The backend returned unexpected application details.')
        }
        setDetailState({ kind: 'loaded', application: body.application })
      } catch (caught) {
        if (controller.signal.aborted) {
          return
        }
        setDetailState({
          kind: 'error',
          applicationId,
          message:
            caught instanceof Error
              ? caught.message
              : 'Application details could not be loaded.',
        })
      }
    }
    void loadDetail()
    return () => controller.abort()
  }, [refreshKey, reloadKey, selectedId])

  const application =
    detailState.kind === 'loaded' &&
    detailState.application.id === selectedId
      ? detailState.application
      : null

  useEffect(() => {
    if (application === null) {
      return
    }
    setSplitCompany(application.company)
    setSplitRole('')
    setSplitPeriod('')
    setEmailModes({})
    setEventDrafts(
      Object.fromEntries(
        application.events
          .filter(
            (event): event is ApplicationEvent & {
              event_type: EventType
              occurred_at: string
            } =>
              event.event_action === 'record' &&
              event.event_type !== null &&
              event.occurred_at !== null &&
              !event.is_superseded,
          )
          .map((event) => [
            event.id,
            {
              event_type: event.event_type,
              interview_round: event.interview_round,
              occurred_at: localDateTime(event.occurred_at),
            },
          ]),
      ),
    )
  }, [application?.id, application?.events])

  function reload() {
    setError(null)
    setNotice(null)
    setReloadKey((current) => current + 1)
  }

  function requestMerge(sourceId: string) {
    if (selectedId !== null && sourceId && !busy) {
      setPendingMerge({ targetId: selectedId, sourceId })
    }
  }

  async function performMerge(targetId: string, sourceId: string) {
    if (!targetId || !sourceId || busy) {
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const response = await fetch(`/api/applications/${targetId}/merge`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        cache: 'no-store',
        body: JSON.stringify({ source_application_id: sourceId }),
      })
      const body: unknown = await readJson(response)
      if (!response.ok || !isApplicationDetail(body)) {
        setError(apiError(body, 'The applications could not be merged.'))
        return
      }
      setSelectedId(body.application.id)
      setMergeSourceId('')
      setPendingMerge(null)
      setNotice('Applications merged. Email and event history were retained.')
      setReloadKey((current) => current + 1)
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : 'The applications could not be merged.',
      )
    } finally {
      setBusy(false)
    }
  }

  async function split() {
    if (application === null || busy) {
      return
    }
    const moveEmailIds = Object.entries(emailModes)
      .filter(([, mode]) => mode === 'move')
      .map(([emailId]) => emailId)
    const sharedEmailIds = Object.entries(emailModes)
      .filter(([, mode]) => mode === 'also_link')
      .map(([emailId]) => emailId)
    if (moveEmailIds.length + sharedEmailIds.length === 0) {
      setError('Choose at least one message to move or also link.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const response = await fetch(
        `/api/applications/${application.id}/split`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          cache: 'no-store',
          body: JSON.stringify({
            company: splitCompany,
            role: splitRole.trim() || null,
            internship_period: splitPeriod.trim() || null,
            move_email_ids: moveEmailIds,
            shared_email_ids: sharedEmailIds,
          }),
        },
      )
      const body: unknown = await readJson(response)
      if (!response.ok || !isApplicationDetail(body)) {
        setError(apiError(body, 'The application could not be split.'))
        return
      }
      setSelectedId(body.application.id)
      setNotice('New application created and selected message history assigned.')
      setReloadKey((current) => current + 1)
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : 'The application could not be split.',
      )
    } finally {
      setBusy(false)
    }
  }

  async function correctEvent(eventId: string, retract: boolean) {
    if (application === null || busy) {
      return
    }
    const draft = eventDrafts[eventId]
    if (!retract && (!draft || !draft.occurred_at)) {
      setError('Enter a valid event timestamp.')
      return
    }
    const occurredAt = draft ? new Date(draft.occurred_at) : null
    if (!retract && (occurredAt === null || Number.isNaN(occurredAt.getTime()))) {
      setError('Enter a valid event timestamp.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const bodyPayload = retract
        ? { action: 'retract' }
        : {
            action: 'replace',
            event_type: draft.event_type,
            interview_round:
              draft.event_type === 'interview' ? draft.interview_round : null,
            occurred_at: occurredAt?.toISOString(),
          }
      const response = await fetch(
        `/api/applications/${application.id}/events/${eventId}/correction`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          cache: 'no-store',
          body: JSON.stringify(bodyPayload),
        },
      )
      const body: unknown = await readJson(response)
      if (!response.ok || !isApplicationDetail(body)) {
        setError(apiError(body, 'The event correction could not be saved.'))
        return
      }
      setNotice(
        retract
          ? 'Event retracted; the original remains in history.'
          : 'Correction saved as a replacement event.',
      )
      setReloadKey((current) => current + 1)
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : 'The event correction could not be saved.',
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="applications-card" aria-labelledby="applications-heading">
      <header className="applications-header">
        <div>
          <p className="eyebrow">Application history</p>
          <h2 id="applications-heading">Applications</h2>
          <p className="applications-description">
            Group confirmed recruiting messages and review their event history.
          </p>
        </div>
        <button
          className="button button--secondary"
          onClick={() => void reload()}
          type="button"
        >
          Refresh applications
        </button>
      </header>

      {notice && (
        <p className="applications-notice" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="applications-error" role="alert">
          {error}
        </p>
      )}
      {pendingMerge !== null && (
        <section
          className="application-merge-confirmation"
          role="alertdialog"
          aria-labelledby="merge-confirmation-heading"
          aria-describedby="merge-confirmation-description"
        >
          <h3 id="merge-confirmation-heading">Confirm application merge</h3>
          <p id="merge-confirmation-description">
            Merge{' '}
            {applicationLabel(
              applications.find((item) => item.id === pendingMerge.sourceId),
            )}{' '}
            into{' '}
            {applicationLabel(
              applications.find((item) => item.id === pendingMerge.targetId),
            )}
            ? The source
            application record and identity will be removed. Its linked email
            and event history will move to the target. This action cannot be
            undone.
          </p>
          <div className="application-actions">
            <button
              className="button button--secondary"
              disabled={busy}
              onClick={() => setPendingMerge(null)}
              type="button"
            >
              Cancel merge
            </button>
            <button
              className="button button--primary"
              disabled={busy}
              onClick={() =>
                void performMerge(pendingMerge.targetId, pendingMerge.sourceId)
              }
              type="button"
            >
              Confirm merge
            </button>
          </div>
        </section>
      )}
      {loadState.kind === 'loading' && (
        <p className="applications-muted" role="status">
          Loading applications…
        </p>
      )}
      {loadState.kind === 'unauthenticated' && (
        <p className="applications-muted" role="status">
          Sign in to view applications.
        </p>
      )}
      {loadState.kind === 'error' && (
        <div>
          <p className="applications-error" role="alert">
            {loadState.message}
          </p>
          <button
            className="button button--secondary"
            onClick={() => void reload()}
            type="button"
          >
            Retry
          </button>
        </div>
      )}
      {loadState.kind === 'loaded' && applications.length === 0 && (
        <p className="applications-muted" role="status">
          No applications are available yet. Confirm a recruiting classification
          to create one.
        </p>
      )}
      {loadState.kind === 'loaded' && applications.length > 0 && (
        <div className="applications-layout">
          <nav className="application-list" aria-label="Applications">
            {applications.map((item) => (
              <button
                key={item.id}
                className="application-list-item"
                aria-pressed={item.id === selectedId}
                onClick={() => setSelectedId(item.id)}
                type="button"
              >
                <strong>{item.company}</strong>
                <span>{item.role ?? 'Role not known'}</span>
                <span>{item.internship_period ?? 'Period not known'}</span>
                <span>
                  {item.is_incomplete ? 'Incomplete · ' : ''}
                  {formatEvent(item.current_status)}
                </span>
              </button>
            ))}
          </nav>

          <div className="application-detail">
            {detailState.kind === 'loading' && (
              <p className="applications-muted" role="status">
                Loading application history…
              </p>
            )}
            {detailState.kind === 'error' &&
              detailState.applicationId === selectedId && (
                <p className="applications-error" role="alert">
                  {detailState.message}
                </p>
              )}
            {application && (
              <>
                <section className="application-summary">
                  <h3>
                    {application.company}
                    {application.role ? ` · ${application.role}` : ''}
                  </h3>
                  <p>
                    {application.internship_period ?? 'Internship period unknown'}
                    {' · '}
                    Current status: {formatEvent(application.current_status)}
                    {application.is_incomplete ? ' · Incomplete' : ''}
                  </p>
                  {application.data_quality_issues.length > 0 && (
                    <p className="applications-warning" role="status">
                      History needs correction:{' '}
                      {application.data_quality_issues
                        .map((issue) => issue.replaceAll('_', ' '))
                        .join('; ')}
                    </p>
                  )}
                </section>

                <ApplicationManagement
                  application={application}
                  applications={applications}
                  busy={busy}
                  emailModes={emailModes}
                  mergeSourceId={mergeSourceId}
                  onEmailModeChange={(emailId, mode) =>
                    setEmailModes((current) => ({
                      ...current,
                      [emailId]: mode,
                    }))
                  }
                  onMergeSourceChange={setMergeSourceId}
                  onRequestMerge={requestMerge}
                  onSplit={() => void split()}
                  onSplitCompanyChange={setSplitCompany}
                  onSplitPeriodChange={setSplitPeriod}
                  onSplitRoleChange={setSplitRole}
                  splitCompany={splitCompany}
                  splitPeriod={splitPeriod}
                  splitRole={splitRole}
                />
                <ApplicationEventHistory
                  application={application}
                  busy={busy}
                  eventDrafts={eventDrafts}
                  eventTypes={eventTypes}
                  onCorrect={(eventId, retract) =>
                    void correctEvent(eventId, retract)
                  }
                  setEventDrafts={setEventDrafts}
                />
              </>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
