import { useCallback, useEffect, useState, type FormEvent } from 'react'
import './GmailSyncPanel.css'

type SyncPerformanceMetrics = {
  gmail_metadata_list_attempts: number
  gmail_metadata_list_duration_ms: number
  gmail_candidate_list_attempts: number
  gmail_candidate_list_duration_ms: number
  gmail_metadata_attempts: number
  gmail_metadata_duration_ms: number
  gmail_content_attempts: number
  gmail_content_duration_ms: number
  stored_metadata_lookup_calls: number
  stored_metadata_lookup_duration_ms: number
  stored_metadata_reuses: number
  candidate_messages_checked: number
  prefilter_matches: number
  prefilter_duration_ms: number
  classifier_runs: number
  classifier_duration_ms: number
  classifier_inference_samples: number
  classifier_prompt_tokens: number
  classifier_prompt_tokens_processed: number
  classifier_cached_prompt_tokens: number
  classifier_prompt_prefill_duration_ms: number
  classifier_prompt_cache_build_duration_ms: number
  classifier_generation_tokens: number
  classifier_generation_duration_ms: number
  classifier_peak_memory_mb_max: number
  gmail_failed_attempts: number
  gmail_retries: number
  gmail_retry_sleep_ms: number
}

type SyncRun = {
  requested_start_at: string
  requested_end_at: string
  status: 'running' | 'completed' | 'partial' | 'failed' | 'cancelled'
  phase: 'metadata' | 'classification' | 'completed'
  metadata_covered_through_at: string | null
  classification_covered_through_at: string | null
  current_window_start_at: string | null
  current_window_end_at: string | null
  cancel_requested: boolean
  started_at: string
  last_progress_at: string
  finished_at: string | null
  pages_processed: number
  messages_found: number
  messages_inserted: number
  messages_duplicate: number
  messages_skipped: number
  messages_failed: number
  error_categories: string[]
  performance_metrics: SyncPerformanceMetrics
}

type GmailConnectionStatus = 'connected' | 'reauthorization_required' | null

type SyncPanelState =
  | { kind: 'loading' }
  | { kind: 'unauthenticated' }
  | {
      kind: 'ready'
      connectionStatus: GmailConnectionStatus
      syncRun: SyncRun | null
    }
  | { kind: 'error'; message: string }

class ApiError extends Error {
  readonly code: string

  constructor(code: string) {
    super(code)
    this.code = code
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isSyncPerformanceMetrics(
  value: unknown,
): value is SyncPerformanceMetrics {
  return (
    isRecord(value) &&
    Number.isInteger(value.gmail_metadata_list_attempts) &&
    Number.isInteger(value.gmail_metadata_list_duration_ms) &&
    Number.isInteger(value.gmail_candidate_list_attempts) &&
    Number.isInteger(value.gmail_candidate_list_duration_ms) &&
    Number.isInteger(value.gmail_metadata_attempts) &&
    Number.isInteger(value.gmail_metadata_duration_ms) &&
    Number.isInteger(value.gmail_content_attempts) &&
    Number.isInteger(value.gmail_content_duration_ms) &&
    Number.isInteger(value.stored_metadata_lookup_calls) &&
    Number.isInteger(value.stored_metadata_lookup_duration_ms) &&
    Number.isInteger(value.stored_metadata_reuses) &&
    Number.isInteger(value.candidate_messages_checked) &&
    Number.isInteger(value.prefilter_matches) &&
    Number.isInteger(value.prefilter_duration_ms) &&
    Number.isInteger(value.classifier_runs) &&
    Number.isInteger(value.classifier_duration_ms) &&
    Number.isInteger(value.classifier_inference_samples) &&
    Number.isInteger(value.classifier_prompt_tokens) &&
    Number.isInteger(value.classifier_prompt_tokens_processed) &&
    Number.isInteger(value.classifier_cached_prompt_tokens) &&
    Number.isInteger(value.classifier_prompt_prefill_duration_ms) &&
    Number.isInteger(value.classifier_prompt_cache_build_duration_ms) &&
    Number.isInteger(value.classifier_generation_tokens) &&
    Number.isInteger(value.classifier_generation_duration_ms) &&
    Number.isInteger(value.classifier_peak_memory_mb_max) &&
    Number.isInteger(value.gmail_failed_attempts) &&
    Number.isInteger(value.gmail_retries) &&
    Number.isInteger(value.gmail_retry_sleep_ms) &&
    Object.values(value).every(
      (metric) =>
        typeof metric === 'number' &&
        Number.isInteger(metric) &&
        metric >= 0,
    )
  )
}

function isSyncRun(value: unknown): value is SyncRun {
  return (
    isRecord(value) &&
    typeof value.requested_start_at === 'string' &&
    typeof value.requested_end_at === 'string' &&
    (value.status === 'running' ||
      value.status === 'completed' ||
      value.status === 'partial' ||
      value.status === 'failed' ||
      value.status === 'cancelled') &&
    (value.phase === 'metadata' ||
      value.phase === 'classification' ||
      value.phase === 'completed') &&
    (value.metadata_covered_through_at === null ||
      typeof value.metadata_covered_through_at === 'string') &&
    (value.classification_covered_through_at === null ||
      typeof value.classification_covered_through_at === 'string') &&
    (value.current_window_start_at === null ||
      typeof value.current_window_start_at === 'string') &&
    (value.current_window_end_at === null ||
      typeof value.current_window_end_at === 'string') &&
    typeof value.cancel_requested === 'boolean' &&
    typeof value.started_at === 'string' &&
    typeof value.last_progress_at === 'string' &&
    (value.finished_at === null || typeof value.finished_at === 'string') &&
    Number.isInteger(value.pages_processed) &&
    Number.isInteger(value.messages_found) &&
    Number.isInteger(value.messages_inserted) &&
    Number.isInteger(value.messages_duplicate) &&
    Number.isInteger(value.messages_skipped) &&
    Number.isInteger(value.messages_failed) &&
    Array.isArray(value.error_categories) &&
    value.error_categories.every((category) => typeof category === 'string') &&
    isSyncPerformanceMetrics(value.performance_metrics)
  )
}

function isSyncRunResponse(value: unknown): value is { sync_run: SyncRun } {
  return isRecord(value) && 'sync_run' in value && isSyncRun(value.sync_run)
}

function isSyncStatusResponse(
  value: unknown,
): value is {
  connection_status: GmailConnectionStatus
  sync_run: SyncRun | null
} {
  return (
    isRecord(value) &&
    (value.connection_status === null ||
      value.connection_status === 'connected' ||
      value.connection_status === 'reauthorization_required') &&
    'sync_run' in value &&
    (value.sync_run === null || isSyncRun(value.sync_run))
  )
}

function errorCodeFromResponse(value: unknown): string {
  return isRecord(value) && typeof value.error === 'string'
    ? value.error
    : 'unexpected_api_response'
}

function errorMessage(code: string): string {
  switch (code) {
    case 'google_account_not_found':
      return 'Connect Gmail before starting a sync.'
    case 'reauthorization_required':
      return 'Gmail needs to be reconnected before syncing.'
    case 'sync_already_running':
      return 'A Gmail sync is already running. Its status has been refreshed.'
    case 'sync_run_superseded':
      return 'This sync was superseded by a newer run. Refresh its status.'
    case 'sync_not_running':
      return 'There is no active Gmail sync to cancel.'
    case 'extended_lookback_confirmation_required':
      return 'Confirm the extended lookback period before continuing.'
    case 'invalid_lookback_months':
      return 'Choose a lookback period between 1 and 24 months.'
    case 'database_unavailable':
    case 'database_not_configured':
      return 'Sync status is temporarily unavailable. Try again shortly.'
    case 'sync_configuration_invalid':
      return 'Gmail sync is not configured correctly.'
    case 'authentication_required':
      return 'Connect Gmail to continue.'
    default:
      return 'The request could not be completed. Try again.'
  }
}

function oauthFeedbackMessage(status: string, reason: string | null): string {
  if (status === 'connected') {
    return 'Gmail connected successfully.'
  }

  switch (reason) {
    case 'access_denied':
      return 'Google access was not approved. You can try connecting again.'
    case 'authorization_expired':
      return 'The Google authorization expired. Please try again.'
    case 'signed_in_identity_mismatch':
      return 'The Google account did not match the existing ApplicationFlow account.'
    case 'invalid_state':
      return 'The Google authorization could not be verified. Please try again.'
    default:
      return 'Gmail could not be connected. Please try again.'
  }
}

async function fetchSyncStatus(signal?: AbortSignal): Promise<SyncPanelState> {
  const response = await fetch('/api/sync/status', {
    cache: 'no-store',
    signal,
  })
  if (response.status === 401) {
    return { kind: 'unauthenticated' }
  }

  const body: unknown = await response.json()
  if (!response.ok) {
    throw new ApiError(errorCodeFromResponse(body))
  }
  if (!isSyncStatusResponse(body)) {
    throw new Error('Backend returned an unexpected sync status response.')
  }

  return {
    kind: 'ready',
    connectionStatus: body.connection_status,
    syncRun: body.sync_run,
  }
}

function formatTimestamp(value: string): string {
  const timestamp = new Date(value)
  return Number.isNaN(timestamp.getTime())
    ? value
    : timestamp.toLocaleString()
}

function formatDate(value: string): string {
  const timestamp = new Date(value)
  return Number.isNaN(timestamp.getTime())
    ? value
    : timestamp.toLocaleDateString()
}

function coveragePercent(
  start: string,
  end: string,
  coveredThrough: string | null,
): number {
  const startTime = new Date(start).getTime()
  const endTime = new Date(end).getTime()
  const coveredTime = coveredThrough
    ? new Date(coveredThrough).getTime()
    : startTime
  if (
    Number.isNaN(startTime) ||
    Number.isNaN(endTime) ||
    Number.isNaN(coveredTime) ||
    endTime <= startTime
  ) {
    return 0
  }
  return Math.min(
    100,
    Math.max(
      0,
      Math.floor(((coveredTime - startTime) / (endTime - startTime)) * 100),
    ),
  )
}

function formatDuration(milliseconds: number): string {
  return milliseconds < 1000
    ? `${milliseconds} ms`
    : `${(milliseconds / 1000).toFixed(1)} s`
}

function syncFailureMessage(
  syncRun: SyncRun,
  connectionStatus: GmailConnectionStatus,
): string {
  if (syncRun.error_categories.includes('sync_interrupted')) {
    return 'The sync was interrupted. Work already saved was kept; run sync again to continue.'
  }
  if (syncRun.error_categories.includes('reauthorization_required')) {
    return connectionStatus === 'reauthorization_required'
      ? 'Gmail needs to be reconnected before another sync.'
      : 'That sync failed before Gmail was reconnected. Run sync again.'
  }
  if (syncRun.messages_failed > 0) {
    return 'Some messages could not be processed. Run sync again to retry.'
  }
  if (syncRun.status === 'failed') {
    return 'The sync failed. Check your Gmail connection and try again.'
  }
  return 'The sync completed with errors. Run sync again to retry.'
}

type GmailSyncPanelProps = {
  onSyncCompleted: () => void
}

export default function GmailSyncPanel({
  onSyncCompleted,
}: GmailSyncPanelProps) {
  const [syncState, setSyncState] = useState<SyncPanelState>({
    kind: 'loading',
  })
  const [lookbackMonths, setLookbackMonths] = useState('6')
  const [confirmExtendedLookback, setConfirmExtendedLookback] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [canceling, setCanceling] = useState(false)
  const [reauthorizationRequired, setReauthorizationRequired] = useState(false)
  const [syncError, setSyncError] = useState<string | null>(null)
  const [oauthFeedback, setOauthFeedback] = useState<string | null>(null)

  const refreshSyncStatus = useCallback(async (signal?: AbortSignal) => {
    try {
      const state = await fetchSyncStatus(signal)
      setSyncState(state)
      setReauthorizationRequired(
        state.kind === 'ready' &&
          state.connectionStatus === 'reauthorization_required',
      )
    } catch (error) {
      if (signal?.aborted) {
        return
      }
      setSyncState({
        kind: 'error',
        message:
          error instanceof ApiError
            ? errorMessage(error.code)
            : 'Unable to load Gmail sync status. Try again.',
      })
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void refreshSyncStatus(controller.signal)
    return () => controller.abort()
  }, [refreshSyncStatus])

  useEffect(() => {
    const url = new URL(window.location.href)
    const status = url.searchParams.get('google_oauth')
    if (status === null) {
      return
    }

    if (status === 'connected') {
      setReauthorizationRequired(false)
    }
    setOauthFeedback(
      oauthFeedbackMessage(status, url.searchParams.get('reason')),
    )
    url.searchParams.delete('google_oauth')
    url.searchParams.delete('reason')
    window.history.replaceState(
      {},
      document.title,
      `${url.pathname}${url.search}${url.hash}`,
    )
  }, [])

  const syncStatus =
    syncState.kind === 'ready' ? syncState.syncRun?.status : undefined
  const shouldPoll = syncing || syncStatus === 'running'
  const activeSync =
    syncState.kind === 'ready' &&
    syncState.syncRun?.status === 'running'

  useEffect(() => {
    if (!shouldPoll) {
      return
    }

    const controller = new AbortController()
    const intervalId = window.setInterval(() => {
      void refreshSyncStatus(controller.signal)
    }, 5000)

    return () => {
      window.clearInterval(intervalId)
      controller.abort()
    }
  }, [refreshSyncStatus, shouldPoll])

  const extendedLookback = Number(lookbackMonths) > 6
  const parsedLookbackMonths = Number(lookbackMonths)
  const validLookback =
    Number.isInteger(parsedLookbackMonths) &&
    parsedLookbackMonths >= 1 &&
    parsedLookbackMonths <= 24
  const needsReauthorization =
    reauthorizationRequired ||
    (syncState.kind === 'ready' &&
      syncState.connectionStatus === 'reauthorization_required')
  const displayedSyncRun =
    syncState.kind === 'ready' ? syncState.syncRun : null

  async function cancelSync() {
    setSyncError(null)
    setCanceling(true)
    try {
      const response = await fetch('/api/sync/cancel', { method: 'POST' })
      const body: unknown = await response.json()
      if (!response.ok) {
        throw new ApiError(errorCodeFromResponse(body))
      }
      if (!isSyncRunResponse(body)) {
        throw new Error(
          'Backend returned an unexpected sync cancellation result.',
        )
      }
      const cancelledRun = body.sync_run
      setSyncState((current) =>
        current.kind === 'ready'
          ? { ...current, syncRun: cancelledRun }
          : current,
      )
    } catch (error) {
      setSyncError(
        error instanceof ApiError
          ? errorMessage(error.code)
          : 'Unable to request sync cancellation. Try again.',
      )
      await refreshSyncStatus()
    } finally {
      setCanceling(false)
    }
  }

  async function startSync(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSyncError(null)

    if (!validLookback) {
      return
    }
    if (extendedLookback && !confirmExtendedLookback) {
      return
    }

    setSyncing(true)
    try {
      const response = await fetch('/api/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          lookback_months: parsedLookbackMonths,
          confirm_extended_lookback: confirmExtendedLookback,
        }),
      })
      const body: unknown = await response.json()
      if (!response.ok) {
        throw new ApiError(errorCodeFromResponse(body))
      }
      if (
        !isRecord(body) ||
        !('sync_run' in body) ||
        !isSyncRun(body.sync_run)
      ) {
        throw new Error('Backend returned an unexpected sync result.')
      }

      setSyncState({
        kind: 'ready',
        connectionStatus: 'connected',
        syncRun: body.sync_run,
      })
      setReauthorizationRequired(false)
      if (body.sync_run.status !== 'running') {
        onSyncCompleted()
      }
    } catch (error) {
      const requiresReauthorization =
        error instanceof ApiError && error.code === 'reauthorization_required'
      setReauthorizationRequired(requiresReauthorization)
      setSyncError(
        requiresReauthorization
          ? null
          : error instanceof ApiError
            ? errorMessage(error.code)
            : 'Unable to start Gmail sync. Check your connection and try again.',
      )
      await refreshSyncStatus()
    } finally {
      setSyncing(false)
    }
  }

  return (
    <section className="sync-card" aria-labelledby="sync-heading">
      <div className="sync-heading">
        <div>
          <p className="eyebrow">Gmail</p>
          <h2 id="sync-heading">Manual synchronization</h2>
          <p className="sync-description">
            Import message metadata without changing anything in Gmail.
          </p>
        </div>
        {syncState.kind === 'ready' &&
          syncState.connectionStatus === 'connected' && (
            <span className="connection-badge">Gmail connected</span>
          )}
      </div>

      {oauthFeedback && (
        <p className="feedback-message" role="status">
          {oauthFeedback}
        </p>
      )}

      {syncState.kind === 'loading' && (
        <p className="sync-muted" role="status">
          Checking Gmail connection and sync status…
        </p>
      )}

      {syncState.kind === 'unauthenticated' && (
        <div className="connection-prompt">
          <p>Connect your Gmail account to synchronize recruiting messages.</p>
          <a className="button button--primary" href="/api/auth/google/start">
            Connect Gmail
          </a>
        </div>
      )}

      {syncState.kind === 'error' && (
        <div className="connection-prompt">
          <p className="feedback-message" role="alert">
            {syncState.message}
          </p>
          {reauthorizationRequired && (
            <a className="button button--primary" href="/api/auth/google/start">
              Reconnect Gmail
            </a>
          )}
          <button
            className="button button--secondary"
            onClick={() => void refreshSyncStatus()}
            type="button"
          >
            Retry status check
          </button>
        </div>
      )}

      {syncState.kind === 'ready' && (
        <>
          {displayedSyncRun !== null && (
            <div className="sync-status" aria-live="polite">
              <p
                className={`run-state run-state--${displayedSyncRun.status}`}
              >
                {displayedSyncRun.status === 'running' &&
                  'Synchronization is running'}
                {displayedSyncRun.status === 'completed' &&
                  `Last sync completed ${formatTimestamp(displayedSyncRun.finished_at ?? displayedSyncRun.started_at)}`}
                {displayedSyncRun.status === 'partial' &&
                  'Last sync completed with some failures'}
                {displayedSyncRun.status === 'failed' && 'Last sync failed'}
                {displayedSyncRun.status === 'cancelled' &&
                  'Synchronization was cancelled'}
              </p>
              {displayedSyncRun.status === 'running' && (
                <p className="sync-muted">
                  Progress is saved as each date window completes. Last progress:{' '}
                  {formatTimestamp(displayedSyncRun.last_progress_at)}.
                </p>
              )}
              {displayedSyncRun.status === 'running' &&
                displayedSyncRun.cancel_requested && (
                  <p className="sync-muted" role="status">
                    Cancellation requested. The current operation will stop at
                    its next safe checkpoint.
                  </p>
                )}
              <div className="sync-progress-list">
                {displayedSyncRun.phase === 'classification' && (
                  <p className="sync-muted">
                    Classification checks recruiting-keyword candidates only;
                    other synced messages are not sent to the review queue.
                  </p>
                )}
                {(
                  [
                    [
                      'metadata',
                      'Message metadata',
                      displayedSyncRun.metadata_covered_through_at,
                    ],
                    [
                      'classification',
                      'Recruiting classification',
                      displayedSyncRun.classification_covered_through_at,
                    ],
                  ] as const
                )
                  .filter(
                    ([phase, , covered]) =>
                      covered !== null ||
                      displayedSyncRun.phase === phase,
                  )
                  .map(([phase, label, covered]) => {
                    const percent = coveragePercent(
                      displayedSyncRun.requested_start_at,
                      displayedSyncRun.requested_end_at,
                      covered,
                    )
                    const currentWindowStart =
                      displayedSyncRun.current_window_start_at
                    const currentWindowEnd =
                      displayedSyncRun.current_window_end_at
                    return (
                      <div className="sync-progress" key={phase}>
                        <div className="sync-progress-label">
                          <span>{label}</span>
                          <span>{percent}%</span>
                        </div>
                        <progress
                          aria-label={`${label} lookback coverage`}
                          max="100"
                          value={percent}
                        />
                        <p className="sync-muted">
                          {covered === null ||
                          covered === displayedSyncRun.requested_start_at
                            ? 'No date windows completed yet.'
                            : `Scanned through ${formatDate(covered)} of ${formatDate(displayedSyncRun.requested_end_at)}.`}
                          {currentWindowStart !== null &&
                            currentWindowEnd !== null &&
                            ` ${displayedSyncRun.status === 'running' ? 'Working on' : 'Stopped in'} ${formatDate(currentWindowStart)}–${formatDate(currentWindowEnd)}.`}
                        </p>
                      </div>
                    )
                  })}
              </div>
              <p className="sync-counts">
                {displayedSyncRun.pages_processed} metadata pages ·{' '}
                {displayedSyncRun.messages_found} messages found ·{' '}
                {displayedSyncRun.messages_inserted} saved ·{' '}
                {displayedSyncRun.messages_duplicate} duplicates ·{' '}
                {displayedSyncRun.messages_failed} failed
              </p>
              <details className="sync-performance">
                <summary>Performance details</summary>
                <p className="sync-muted">
                  Aggregate timings and counts only; message IDs and content
                  are not recorded.
                </p>
                <dl>
                  <div>
                    <dt>Gmail metadata search</dt>
                    <dd>
                      {displayedSyncRun.performance_metrics.gmail_metadata_list_attempts}{' '}
                      attempts ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics.gmail_metadata_list_duration_ms,
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt>Candidate Gmail search</dt>
                    <dd>
                      {displayedSyncRun.performance_metrics.gmail_candidate_list_attempts}{' '}
                      attempts ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics.gmail_candidate_list_duration_ms,
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt>Gmail metadata</dt>
                    <dd>
                      {displayedSyncRun.performance_metrics.gmail_metadata_attempts}{' '}
                      attempts ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics.gmail_metadata_duration_ms,
                      )}{' '}
                      ·{' '}
                      {displayedSyncRun.performance_metrics.stored_metadata_lookup_calls}{' '}
                      SQLite lookup{' '}
                      {displayedSyncRun.performance_metrics.stored_metadata_lookup_calls ===
                      1
                        ? 'batch'
                        : 'batches'}{' '}
                      ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics.stored_metadata_lookup_duration_ms,
                      )}{' '}
                      lookup time ·{' '}
                      {displayedSyncRun.performance_metrics.stored_metadata_reuses}{' '}
                      stored timestamps reused
                    </dd>
                  </div>
                  <div>
                    <dt>Candidate content</dt>
                    <dd>
                      {displayedSyncRun.performance_metrics.gmail_content_attempts}{' '}
                      attempts ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics.gmail_content_duration_ms,
                      )}{' '}
                      ·{' '}
                      {displayedSyncRun.performance_metrics.candidate_messages_checked}{' '}
                      checked ·{' '}
                      {displayedSyncRun.performance_metrics.prefilter_matches}{' '}
                      matched ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics.prefilter_duration_ms,
                      )}{' '}
                      filter time
                    </dd>
                  </div>
                  <div>
                    <dt>Classifier</dt>
                    <dd>
                      {displayedSyncRun.performance_metrics.classifier_runs}{' '}
                      {displayedSyncRun.performance_metrics.classifier_runs ===
                      1
                        ? 'run'
                        : 'runs'}{' '}
                      ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics.classifier_duration_ms,
                      )}{' '}
                      · {displayedSyncRun.performance_metrics.classifier_inference_samples}{' '}
                      measured ·{' '}
                      {displayedSyncRun.performance_metrics.classifier_prompt_tokens}{' '}
                      prompt tokens (
                      {displayedSyncRun.performance_metrics
                        .classifier_prompt_tokens_processed}{' '}
                      processed,{' '}
                      {displayedSyncRun.performance_metrics
                        .classifier_cached_prompt_tokens}{' '}
                      cached) in{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics
                          .classifier_prompt_prefill_duration_ms,
                      )}{' '}
                      prefill ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics
                          .classifier_prompt_cache_build_duration_ms,
                      )}{' '}
                      cache setup ·{' '}
                      {displayedSyncRun.performance_metrics
                        .classifier_generation_tokens}{' '}
                      output tokens in{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics
                          .classifier_generation_duration_ms,
                      )}{' '}
                      generation · max{' '}
                      {displayedSyncRun.performance_metrics
                        .classifier_peak_memory_mb_max}{' '}
                      MB
                    </dd>
                  </div>
                  <div>
                    <dt>Gmail retries</dt>
                    <dd>
                      {displayedSyncRun.performance_metrics.gmail_failed_attempts}{' '}
                      failed attempts ·{' '}
                      {displayedSyncRun.performance_metrics.gmail_retries}{' '}
                      retries ·{' '}
                      {formatDuration(
                        displayedSyncRun.performance_metrics.gmail_retry_sleep_ms,
                      )}{' '}
                      backoff
                    </dd>
                  </div>
                </dl>
              </details>
              {(displayedSyncRun.status === 'partial' ||
                displayedSyncRun.status === 'failed') && (
                <p className="feedback-message" role="alert">
                  {syncFailureMessage(
                    displayedSyncRun,
                    syncState.connectionStatus,
                  )}
                </p>
              )}
              {displayedSyncRun.status === 'cancelled' && (
                <p className="sync-muted" role="status">
                  Completed work was preserved. Start another sync when you’re
                  ready to continue.
                </p>
              )}
              {displayedSyncRun.status === 'running' && (
                <button
                  className="button button--secondary sync-cancel-button"
                  disabled={
                    canceling || displayedSyncRun.cancel_requested
                  }
                  onClick={() => void cancelSync()}
                  type="button"
                >
                  {displayedSyncRun.cancel_requested
                    ? 'Cancellation requested…'
                    : canceling
                      ? 'Requesting cancellation…'
                      : 'Cancel sync'}
                </button>
              )}
              {syncError && (
                <p className="feedback-message" role="alert">
                  {syncError}
                </p>
              )}
            </div>
          )}

          {syncState.connectionStatus !== 'connected' && (
            <div className="connection-prompt">
              <p>
                {needsReauthorization
                  ? 'Gmail needs to be reconnected before syncing.'
                  : 'Connect your Gmail account to synchronize recruiting messages.'}
              </p>
              <a
                className="button button--primary"
                href="/api/auth/google/start"
              >
                {needsReauthorization ? 'Reconnect Gmail' : 'Connect Gmail'}
              </a>
            </div>
          )}

          {syncState.connectionStatus === 'connected' && (
            <>
              {displayedSyncRun === null && (
                <p className="sync-muted">No Gmail sync has run yet.</p>
              )}
              {syncError && (
                <p className="feedback-message" role="alert">
                  {syncError}
                </p>
              )}
              <form className="sync-form" onSubmit={startSync}>
                <div className="lookback-field">
                  <label htmlFor="lookback-months">
                    Email lookback period
                  </label>
                  <div className="lookback-input">
                    <input
                      id="lookback-months"
                      aria-describedby={
                        validLookback
                          ? 'lookback-hint'
                          : 'lookback-hint lookback-error'
                      }
                      aria-invalid={!validLookback}
                      max="24"
                      min="1"
                      onChange={(event) => {
                        setLookbackMonths(event.target.value)
                        setConfirmExtendedLookback(false)
                        setSyncError(null)
                      }}
                      required
                      step="1"
                      type="number"
                      value={lookbackMonths}
                    />
                    <span>months</span>
                  </div>
                  <p className="field-hint" id="lookback-hint">
                    Defaults to 6 months. You can choose up to 24.
                  </p>
                  {!validLookback && (
                    <p
                      className="feedback-message"
                      id="lookback-error"
                      role="alert"
                    >
                      Enter a whole number between 1 and 24 months.
                    </p>
                  )}
                </div>

                {extendedLookback && (
                  <label className="confirmation-field">
                    <input
                      checked={confirmExtendedLookback}
                      onChange={(event) =>
                        setConfirmExtendedLookback(event.target.checked)
                      }
                      type="checkbox"
                    />
                    <span>
                      I confirm that this sync will scan more than 6 months of
                      Gmail history.
                    </span>
                  </label>
                )}

                <div className="sync-actions">
                  <button
                    className="button button--primary"
                    disabled={
                      syncing ||
                      activeSync ||
                      !validLookback ||
                      (extendedLookback && !confirmExtendedLookback)
                    }
                    type="submit"
                  >
                    {syncing ? 'Syncing…' : 'Sync Gmail'}
                  </button>
                  <a className="reconnect-link" href="/api/auth/google/start">
                    Reconnect Gmail
                  </a>
                </div>
              </form>
            </>
          )}
        </>
      )}
    </section>
  )
}
