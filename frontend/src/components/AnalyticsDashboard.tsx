import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import {
  EVENT_TYPES,
  formatEvent,
  isApplicationList,
} from './applicationTypes'
import { isAnalyticsResponse } from './analyticsTypes'
import type {
  AnalyticsMetric,
  AnalyticsResult,
} from './analyticsTypes'
import SankeyChart from './SankeyChart'
import './AnalyticsDashboard.css'

type Filters = {
  startDate: string
  endDate: string
  companyId: string
  currentStatus: string
  includeEventlessInSankey: boolean
  includeEventlessInMetrics: boolean
}

type AnalyticsState =
  | { kind: 'loading' }
  | { kind: 'unauthenticated' }
  | { kind: 'error'; message: string }
  | { kind: 'loaded'; result: AnalyticsResult }

type CompanyState =
  | { kind: 'loading' }
  | { kind: 'unauthenticated' }
  | { kind: 'error'; message: string }
  | {
      kind: 'loaded'
      companies: Array<{ id: string; name: string }>
    }

type AnalyticsDashboardProps = {
  refreshKey?: number
}

const INITIAL_FILTERS: Filters = {
  startDate: '',
  endDate: '',
  companyId: '',
  currentStatus: '',
  includeEventlessInSankey: false,
  includeEventlessInMetrics: false,
}

const METRIC_LABELS: Array<{
  key: keyof AnalyticsResult['metrics']
  label: string
}> = [
  { key: 'application_to_interview', label: 'Application to interview' },
  { key: 'interview_to_offer', label: 'Interview to offer' },
  { key: 'application_to_offer', label: 'Application to offer' },
  { key: 'application_to_rejection', label: 'Application to rejection' },
]

function responseMessage(body: unknown, fallback: string): string {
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

function formatMetric(metric: AnalyticsMetric): string {
  return metric.rate === null ? '—' : `${Math.round(metric.rate * 100)}%`
}

export default function AnalyticsDashboard({
  refreshKey = 0,
}: AnalyticsDashboardProps) {
  const [filters, setFilters] = useState<Filters>(INITIAL_FILTERS)
  const [appliedFilters, setAppliedFilters] = useState<Filters>(INITIAL_FILTERS)
  const [filterError, setFilterError] = useState<string | null>(null)
  const [analyticsState, setAnalyticsState] = useState<AnalyticsState>({
    kind: 'loading',
  })
  const [companyState, setCompanyState] = useState<CompanyState>({
    kind: 'loading',
  })
  const [retryKey, setRetryKey] = useState(0)
  const [companyRetryKey, setCompanyRetryKey] = useState(0)

  useEffect(() => {
    const controller = new AbortController()

    async function loadAnalytics() {
      setAnalyticsState({ kind: 'loading' })
      const params = new URLSearchParams({
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
        include_eventless_in_sankey: String(
          appliedFilters.includeEventlessInSankey,
        ),
        include_eventless_in_metrics: String(
          appliedFilters.includeEventlessInMetrics,
        ),
      })
      if (appliedFilters.startDate) {
        params.set('start_date', appliedFilters.startDate)
      }
      if (appliedFilters.endDate) {
        params.set('end_date', appliedFilters.endDate)
      }
      if (appliedFilters.companyId) {
        params.set('company_id', appliedFilters.companyId)
      }
      if (appliedFilters.currentStatus) {
        params.set('current_status', appliedFilters.currentStatus)
      }

      try {
        const response = await fetch(`/api/analytics?${params.toString()}`, {
          cache: 'no-store',
          signal: controller.signal,
        })
        if (response.status === 401) {
          setAnalyticsState({ kind: 'unauthenticated' })
          return
        }
        const body: unknown = await readJson(response)
        if (!response.ok) {
          setAnalyticsState({
            kind: 'error',
            message: responseMessage(
              body,
              `Analytics could not be loaded (HTTP ${response.status}).`,
            ),
          })
          return
        }
        if (!isAnalyticsResponse(body)) {
          throw new Error('The backend returned an unexpected analytics response.')
        }
        setAnalyticsState({ kind: 'loaded', result: body.analytics })
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        setAnalyticsState({
          kind: 'error',
          message:
            error instanceof Error
              ? error.message
              : 'Analytics could not be loaded.',
        })
      }
    }

    void loadAnalytics()
    return () => controller.abort()
  }, [appliedFilters, refreshKey, retryKey])

  useEffect(() => {
    const controller = new AbortController()

    async function loadCompanies() {
      setCompanyState({ kind: 'loading' })
      try {
        const response = await fetch('/api/applications', {
          cache: 'no-store',
          signal: controller.signal,
        })
        if (response.status === 401) {
          setCompanyState({ kind: 'unauthenticated' })
          return
        }
        const body: unknown = await readJson(response)
        if (!response.ok) {
          setCompanyState({
            kind: 'error',
            message: responseMessage(
              body,
              `Companies could not be loaded (HTTP ${response.status}).`,
            ),
          })
          return
        }
        if (!isApplicationList(body)) {
          throw new Error('The backend returned an unexpected application list.')
        }
        const uniqueCompanies = new Map<string, string>()
        for (const application of body.applications) {
          uniqueCompanies.set(application.company_id, application.company)
        }
        setCompanyState({
          kind: 'loaded',
          companies: [...uniqueCompanies]
            .map(([id, name]) => ({ id, name }))
            .sort((left, right) => left.name.localeCompare(right.name)),
        })
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        setCompanyState({
          kind: 'error',
          message:
            error instanceof Error
              ? error.message
              : 'Companies could not be loaded.',
        })
      }
    }

    void loadCompanies()
    return () => controller.abort()
  }, [refreshKey, companyRetryKey])

  function updateFilter<K extends keyof Filters>(
    key: K,
    value: Filters[K],
  ) {
    setFilters((current) => ({ ...current, [key]: value }))
  }

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (
      filters.startDate &&
      filters.endDate &&
      filters.startDate > filters.endDate
    ) {
      setFilterError('The start date must not be after the end date.')
      return
    }
    setFilterError(null)
    setAppliedFilters({ ...filters })
  }

  const companies: Array<{ id: string; name: string }> =
    companyState.kind === 'loaded' ? companyState.companies : []
  const eventlessSankeyApplicationCount =
    analyticsState.kind === 'loaded'
      ? analyticsState.result.sankey_paths.reduce(
          (count, path) => count + path.no_active_event_count,
          0,
        )
      : 0
  const hasNeedsReview =
    analyticsState.kind === 'loaded' &&
    analyticsState.result.sankey_paths.some(
      (path) => path.stages.length === 1 && path.stages[0] === 'needs_review',
    )

  return (
    <section
      className="analytics-card"
      aria-labelledby="analytics-heading"
      aria-busy={analyticsState.kind === 'loading'}
    >
      <header className="analytics-header">
        <div>
          <p className="analytics-eyebrow">Outcomes and progression</p>
          <h2 id="analytics-heading">Application analytics</h2>
          <p className="analytics-description">
            Explore recruiting outcomes and observed movement through your
            application funnel.
          </p>
        </div>
        <button
          className="analytics-secondary-button"
          type="button"
          onClick={() => setRetryKey((current) => current + 1)}
          disabled={analyticsState.kind === 'loading'}
        >
          Refresh analytics
        </button>
      </header>

      <form className="analytics-filters" onSubmit={applyFilters}>
        <label className="analytics-field">
          <span>Application received from</span>
          <input
            type="date"
            value={filters.startDate}
            onChange={(event) => updateFilter('startDate', event.target.value)}
          />
        </label>
        <label className="analytics-field">
          <span>Through</span>
          <input
            type="date"
            value={filters.endDate}
            onChange={(event) => updateFilter('endDate', event.target.value)}
          />
        </label>
        <label className="analytics-field">
          <span>Company</span>
          <select
            value={filters.companyId}
            onChange={(event) => updateFilter('companyId', event.target.value)}
            disabled={companyState.kind !== 'loaded'}
          >
            <option value="">
              {companyState.kind === 'loading'
                ? 'Loading companies…'
                : 'All companies'}
            </option>
            {companies.map((company) => (
              <option key={company.id} value={company.id}>
                {company.name}
              </option>
            ))}
          </select>
        </label>
        <label className="analytics-field">
          <span>Current status</span>
          <select
            value={filters.currentStatus}
            onChange={(event) =>
              updateFilter('currentStatus', event.target.value)
            }
          >
            <option value="">All statuses</option>
            {EVENT_TYPES.map((eventType) => (
              <option key={eventType} value={eventType}>
                {formatEvent(eventType)}
              </option>
            ))}
          </select>
        </label>
        <fieldset className="analytics-inclusion-options">
          <legend>Include eventless applications</legend>
          <label>
            <input
              type="checkbox"
              checked={filters.includeEventlessInSankey}
              onChange={(event) =>
                updateFilter(
                  'includeEventlessInSankey',
                  event.target.checked,
                )
              }
            />
            In Sankey flows
          </label>
          <label>
            <input
              type="checkbox"
              checked={filters.includeEventlessInMetrics}
              onChange={(event) =>
                updateFilter(
                  'includeEventlessInMetrics',
                  event.target.checked,
                )
              }
            />
            In metric denominators
          </label>
        </fieldset>
        <p className="analytics-filter-note">
          Dates are inclusive in your local timezone. The cohort date uses the
          application-received event, or the earliest active event if none is
          recorded.
        </p>
        <div className="analytics-filter-actions">
          <button className="analytics-primary-button" type="submit">
            Apply filters
          </button>
          {filterError !== null && (
            <p className="analytics-error" role="alert">
              {filterError}
            </p>
          )}
        </div>
      </form>

      {companyState.kind === 'error' && (
        <div className="analytics-inline-error" role="alert">
          <p>{companyState.message}</p>
          <button
            className="analytics-secondary-button"
            type="button"
            onClick={() => setCompanyRetryKey((current) => current + 1)}
          >
            Retry company list
          </button>
        </div>
      )}
      {companyState.kind === 'unauthenticated' && (
        <p className="analytics-muted" role="status">
          Sign in to choose a company filter.
        </p>
      )}

      {analyticsState.kind === 'loading' && (
        <p className="analytics-muted" role="status">
          Loading analytics…
        </p>
      )}
      {analyticsState.kind === 'unauthenticated' && (
        <p className="analytics-muted" role="status">
          Sign in to view application analytics.
        </p>
      )}
      {analyticsState.kind === 'error' && (
        <div className="analytics-inline-error" role="alert">
          <p>{analyticsState.message}</p>
          <button
            className="analytics-secondary-button"
            type="button"
            onClick={() => setRetryKey((current) => current + 1)}
          >
            Retry analytics
          </button>
        </div>
      )}
      {analyticsState.kind === 'loaded' && (
        <div className="analytics-results">
          <p className="analytics-result-count" role="status">
            {analyticsState.result.application_count}{' '}
            {analyticsState.result.application_count === 1
              ? 'application'
              : 'applications'}{' '}
            in this cohort
          </p>
          <div className="analytics-metrics">
            {METRIC_LABELS.map(({ key, label }) => {
              const metric = analyticsState.result.metrics[key]
              return (
                <article className="analytics-metric" key={key}>
                  <h3>{label}</h3>
                  <p className="analytics-metric-rate">
                    {formatMetric(metric)}
                  </p>
                  <p className="analytics-metric-detail">
                    {metric.numerator} of {metric.denominator} applications
                  </p>
                </article>
              )
            })}
          </div>
          <p className="analytics-muted analytics-metric-note">
            Outcome rates exclude incomplete applications. Eventless
            applications are excluded from metric denominators unless enabled
            above; incomplete applications remain in Sankey flows.
          </p>

          <section
            className="analytics-funnel"
            aria-labelledby="analytics-funnel-heading"
          >
            <div className="analytics-funnel-header">
              <div>
                <h3 id="analytics-funnel-heading">Observed progression</h3>
                <p className="analytics-muted">
                  Each flow reflects recorded event history; Application
                  received and Under Review are omitted as routine stages;
                  other skipped stages are not inferred.
                </p>
              </div>
            </div>
            {analyticsState.result.sankey_paths.length === 0 ? (
              <p className="analytics-empty">
                No application progression data matches these filters.
              </p>
            ) : (
              <>
                <SankeyChart paths={analyticsState.result.sankey_paths} />
                {hasNeedsReview && (
                  <p className="analytics-muted">
                    Conflicting event histories are grouped under Needs review.
                  </p>
                )}
              </>
            )}
          </section>

          <p className="analytics-muted analytics-footnote">
            {analyticsState.result.eventless_application_count}{' '}
            {analyticsState.result.eventless_application_count === 1
              ? 'application has'
              : 'applications have'}{' '}
            no active recorded events. When included in Sankey flows, they
            are grouped under No Response, representing an application
            received without a later response.
            {eventlessSankeyApplicationCount > 0 &&
              ` ${eventlessSankeyApplicationCount} eventless application${eventlessSankeyApplicationCount === 1 ? ' is' : 's are'} included in Sankey flows.`}
          </p>
        </div>
      )}
    </section>
  )
}
