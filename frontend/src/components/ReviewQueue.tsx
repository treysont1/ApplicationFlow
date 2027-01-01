import { useEffect, useState, type FormEvent } from 'react'
import './ReviewQueue.css'

const EVENT_TYPES = [
  'application_received',
  'under_review',
  'online_assessment',
  'interview',
  'rejected',
  'offer',
  'withdrawn',
] as const

const REVIEW_REASON_MESSAGES: Record<string, string> = {
  confidence_below_threshold: 'Confidence is below the review threshold.',
  company_missing: 'Company is missing.',
  conflicting_internship_periods:
    'Conflicting internship periods require review.',
  event_type_missing: 'Recruiting event is missing.',
  human_review_required: 'Please confirm the model result.',
  incomplete_correction: 'The correction needs more information.',
  internship_period_missing: 'Internship period is missing.',
  interview_round_missing: 'Interview round is missing.',
  interview_round_not_applicable: 'Interview round does not apply to this event.',
  invalid_extraction: 'The model result could not be validated.',
  role_missing: 'Role is missing.',
}

type EventType = (typeof EVENT_TYPES)[number]

type ClassificationFields = {
  is_recruiting_related: boolean
  company: string | null
  role: string | null
  internship_period: string | null
  event_type: EventType | null
  interview_round: number | null
}

type ClassificationResult = ClassificationFields & {
  confidence?: number
}

type ReviewClassification = {
  id: string
  email_id: string
  received_at: string
  ai_result: ClassificationResult | null
  human_correction: ClassificationFields | null
  current_result: ClassificationResult | null
  review_status: 'review_required'
  review_reasons: string[]
}

type MessagePreview = {
  sender: string | null
  subject: string | null
  body_text: string
  received_at: string
}

type QueueState =
  | { kind: 'loading' }
  | { kind: 'unauthenticated' }
  | { kind: 'error'; message: string }
  | { kind: 'loaded'; items: ReviewClassification[] }

type PreviewState =
  | { kind: 'idle' }
  | { kind: 'loading'; classificationId: string }
  | { kind: 'error'; classificationId: string; code: string }
  | {
      kind: 'loaded'
      classificationId: string
      preview: MessagePreview
    }

const EMPTY_FIELDS: ClassificationFields = {
  is_recruiting_related: true,
  company: null,
  role: null,
  internship_period: null,
  event_type: null,
  interview_round: null,
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isEventType(value: unknown): value is EventType {
  return (
    typeof value === 'string' &&
    EVENT_TYPES.some((eventType) => eventType === value)
  )
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === 'string'
}

function isClassificationFields(
  value: unknown,
): value is ClassificationFields {
  return (
    isRecord(value) &&
    typeof value.is_recruiting_related === 'boolean' &&
    isNullableString(value.company) &&
    isNullableString(value.role) &&
    isNullableString(value.internship_period) &&
    (value.event_type === null || isEventType(value.event_type)) &&
    (value.interview_round === null ||
      (typeof value.interview_round === 'number' &&
        Number.isInteger(value.interview_round) &&
        value.interview_round > 0))
  )
}

function isClassificationResult(
  value: unknown,
): value is ClassificationResult {
  if (!isClassificationFields(value)) {
    return false
  }
  return (
    !('confidence' in value) ||
    (typeof value.confidence === 'number' &&
      Number.isFinite(value.confidence) &&
      value.confidence >= 0 &&
      value.confidence <= 1)
  )
}

function isReviewClassification(
  value: unknown,
): value is ReviewClassification {
  return (
    isRecord(value) &&
    typeof value.id === 'string' &&
    typeof value.email_id === 'string' &&
    typeof value.received_at === 'string' &&
    (value.ai_result === null || isClassificationResult(value.ai_result)) &&
    (value.human_correction === null ||
      isClassificationFields(value.human_correction)) &&
    (value.current_result === null ||
      isClassificationResult(value.current_result)) &&
    value.review_status === 'review_required' &&
    Array.isArray(value.review_reasons) &&
    value.review_reasons.every((reason) => typeof reason === 'string')
  )
}

function isReviewQueueResponse(
  value: unknown,
): value is { classifications: ReviewClassification[] } {
  return (
    isRecord(value) &&
    Array.isArray(value.classifications) &&
    value.classifications.every(isReviewClassification)
  )
}

function isMessagePreview(value: unknown): value is MessagePreview {
  return (
    isRecord(value) &&
    isNullableString(value.sender) &&
    isNullableString(value.subject) &&
    typeof value.body_text === 'string' &&
    typeof value.received_at === 'string'
  )
}

function isPreviewResponse(value: unknown): value is { preview: MessagePreview } {
  return isRecord(value) && isMessagePreview(value.preview)
}

function errorCode(value: unknown): string {
  return isRecord(value) && typeof value.error === 'string'
    ? value.error
    : 'unexpected_api_response'
}

function reviewErrorMessage(code: string): string {
  switch (code) {
    case 'authentication_required':
      return 'Sign in to review classifications.'
    case 'gmail_configuration_invalid':
    case 'database_unavailable':
    case 'database_not_configured':
      return 'Review is temporarily unavailable. Try again shortly.'
    default:
      return 'The review queue could not be loaded. Try again.'
  }
}

function previewErrorMessage(code: string): string {
  switch (code) {
    case 'reauthorization_required':
      return 'Reconnect Gmail to preview this message.'
    case 'gmail_message_not_found':
      return 'This message is no longer available in Gmail.'
    case 'gmail_permission_denied':
      return 'Gmail did not allow access to this message.'
    case 'gmail_message_content_unavailable':
      return 'The message content could not be displayed.'
    case 'authentication_required':
      return 'Your session expired. Sign in again to review this message.'
    default:
      return 'The message preview could not be loaded. Try again.'
  }
}

function formatReviewReason(reason: string): string {
  return REVIEW_REASON_MESSAGES[reason] ?? 'This classification needs review.'
}

function fieldsFromResult(
  result: ClassificationResult | null,
): ClassificationFields {
  if (result === null) {
    return { ...EMPTY_FIELDS }
  }
  return {
    is_recruiting_related: result.is_recruiting_related,
    company: result.company,
    role: result.role,
    internship_period: result.internship_period,
    event_type: result.event_type,
    interview_round: result.interview_round,
  }
}

function formatEvent(value: EventType | null): string {
  if (value === null) {
    return 'Event needs review'
  }
  if (value === 'interview') {
    return 'Interview'
  }
  return value
    .split('_')
    .map((part) => part[0].toUpperCase() + part.slice(1))
    .join(' ')
}

function formatTimestamp(value: string): string {
  const timestamp = new Date(value)
  return Number.isNaN(timestamp.getTime())
    ? value
    : timestamp.toLocaleString()
}

function correctionError(fields: ClassificationFields): string | null {
  if (!fields.is_recruiting_related) {
    return null
  }
  if (!fields.company?.trim()) {
    return 'Enter a company.'
  }
  if (!fields.role?.trim()) {
    return 'Enter a role.'
  }
  if (!fields.internship_period?.trim()) {
    return 'Enter an internship period.'
  }
  if (fields.event_type === null) {
    return 'Choose a recruiting event.'
  }
  if (
    fields.event_type === 'interview' &&
    (fields.interview_round === null ||
      !Number.isInteger(fields.interview_round) ||
      fields.interview_round < 1)
  ) {
    return 'Enter a positive interview round.'
  }
  return null
}

function incompleteCorrectionError(
  fields: ClassificationFields,
): string | null {
  if (!fields.is_recruiting_related) {
    return 'Mark the message as recruiting-related to create an incomplete application.'
  }
  if (!fields.company?.trim()) {
    return 'Enter a company to create an incomplete application.'
  }
  if (fields.event_type === null) {
    return 'Choose a recruiting event.'
  }
  if (
    fields.event_type === 'interview' &&
    (fields.interview_round === null ||
      !Number.isInteger(fields.interview_round) ||
      fields.interview_round < 1)
  ) {
    return 'Enter a positive interview round.'
  }
  return null
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    throw new Error('The backend returned an invalid response.')
  }
}

type ReviewQueueProps = {
  refreshKey?: number
  onReviewSaved?: () => void
}

export default function ReviewQueue({
  refreshKey = 0,
  onReviewSaved,
}: ReviewQueueProps) {
  const [queueState, setQueueState] = useState<QueueState>({
    kind: 'loading',
  })
  const [reloadKey, setReloadKey] = useState(0)
  const [previewReloadKey, setPreviewReloadKey] = useState(0)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [proceedWithoutEvidenceId, setProceedWithoutEvidenceId] = useState<
    string | null
  >(null)
  const [previewState, setPreviewState] = useState<PreviewState>({
    kind: 'idle',
  })
  const [draft, setDraft] = useState<ClassificationFields>({
    ...EMPTY_FIELDS,
  })
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()

    async function loadQueue() {
      setQueueState((current) =>
        current.kind === 'loaded' ? current : { kind: 'loading' },
      )
      try {
        const response = await fetch('/api/classifications/review', {
          cache: 'no-store',
          signal: controller.signal,
        })
        if (response.status === 401) {
          setQueueState({ kind: 'unauthenticated' })
          return
        }
        const body: unknown = await readJson(response)
        if (!response.ok) {
          setQueueState({
            kind: 'error',
            message: reviewErrorMessage(errorCode(body)),
          })
          return
        }
        if (!isReviewQueueResponse(body)) {
          throw new Error('The backend returned an unexpected review queue.')
        }
        setQueueState({ kind: 'loaded', items: body.classifications })
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        setQueueState({
          kind: 'error',
          message:
            error instanceof Error
              ? error.message
              : 'The review queue could not be loaded. Try again.',
        })
      }
    }

    void loadQueue()
    return () => controller.abort()
  }, [refreshKey, reloadKey])

  const items = queueState.kind === 'loaded' ? queueState.items : []
  const selectedItem = items.find((item) => item.id === selectedId) ?? null

  useEffect(() => {
    if (
      queueState.kind === 'loaded' &&
      (selectedId === null ||
        !queueState.items.some((item) => item.id === selectedId))
    ) {
      setSelectedId(queueState.items[0]?.id ?? null)
    }
  }, [queueState, selectedId])

  useEffect(() => {
    if (selectedId === null) {
      setPreviewState({ kind: 'idle' })
      setProceedWithoutEvidenceId(null)
      return
    }

    const classificationId = selectedId
    const controller = new AbortController()
    setPreviewState({ kind: 'loading', classificationId })
    setProceedWithoutEvidenceId(null)

    async function loadPreview() {
      try {
        const response = await fetch(
          `/api/classifications/${classificationId}/preview`,
          { cache: 'no-store', signal: controller.signal },
        )
        if (response.status === 401) {
          setPreviewState({
            kind: 'error',
            classificationId,
            code: 'authentication_required',
          })
          return
        }
        const body: unknown = await readJson(response)
        if (!response.ok) {
          setPreviewState({
            kind: 'error',
            classificationId,
            code: errorCode(body),
          })
          return
        }
        if (!isPreviewResponse(body)) {
          throw new Error('The backend returned an unexpected message preview.')
        }
        setPreviewState({
          kind: 'loaded',
          classificationId,
          preview: body.preview,
        })
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        setPreviewState({
          kind: 'error',
          classificationId,
          code:
            error instanceof Error
              ? 'unexpected_api_response'
              : 'gmail_preview_unavailable',
        })
      }
    }

    void loadPreview()
    return () => controller.abort()
  }, [previewReloadKey, selectedId])

  useEffect(() => {
    if (selectedItem !== null) {
      setDraft(fieldsFromResult(selectedItem.current_result))
      setFormError(null)
    } else if (selectedId === null) {
      setDraft({ ...EMPTY_FIELDS })
    }
  }, [selectedId])

  const activePreviewState: PreviewState =
    selectedItem === null
      ? { kind: 'idle' }
      : previewState.kind !== 'idle' &&
          previewState.classificationId === selectedItem.id
        ? previewState
        : { kind: 'loading', classificationId: selectedItem.id }
  const previewLoaded = activePreviewState.kind === 'loaded'
  const proceedingWithoutEvidence =
    activePreviewState.kind === 'error' &&
    proceedWithoutEvidenceId === selectedItem?.id

  async function saveCorrection(
    event: FormEvent<HTMLFormElement> | undefined,
    confirmIncomplete = false,
  ) {
    event?.preventDefault()
    if (selectedItem === null) {
      return
    }
    if (!previewLoaded && !proceedingWithoutEvidence) {
      return
    }
    const classificationId = selectedItem.id

    const validationError = confirmIncomplete
      ? incompleteCorrectionError(draft)
      : correctionError(draft)
    if (validationError !== null) {
      setFormError(validationError)
      return
    }

    const correction: ClassificationFields = draft.is_recruiting_related
      ? {
          ...draft,
          company: draft.company?.trim() || null,
          role: draft.role?.trim() || null,
          internship_period: draft.internship_period?.trim() || null,
          interview_round:
            draft.event_type === 'interview' ? draft.interview_round : null,
        }
      : {
          ...EMPTY_FIELDS,
          is_recruiting_related: false,
        }

    setSaving(true)
    setFormError(null)
    setFeedback(null)
    try {
      const response = await fetch(
        `/api/classifications/${classificationId}/correction`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          cache: 'no-store',
          body: JSON.stringify({
            correction,
            ...(confirmIncomplete ? { confirm_incomplete: true } : {}),
          }),
        },
      )
      const body: unknown = await readJson(response)
      if (!response.ok) {
        const code = errorCode(body)
        if (code === 'invalid_correction') {
          setFormError('The correction is incomplete or invalid.')
          return
        }
        setFormError(
          code === 'classification_not_found'
            ? 'This review item is no longer available.'
            : 'The correction could not be saved. Try again.',
        )
        return
      }
      if (
        !isRecord(body) ||
        !isRecord(body.classification) ||
        body.classification.review_status !== 'corrected'
      ) {
        throw new Error('The backend returned an unexpected correction.')
      }

      setQueueState((current) =>
        current.kind === 'loaded'
          ? {
              kind: 'loaded',
              items: current.items.filter(
                (item) => item.id !== classificationId,
              ),
            }
          : current,
      )
      setSelectedId(null)
      setFeedback('Review saved. Your correction is now authoritative.')
      onReviewSaved?.()
    } catch (error) {
      setFormError(
        error instanceof Error
          ? error.message
          : 'The correction could not be saved. Try again.',
      )
    } finally {
      setSaving(false)
    }
  }

  function updateDraft<K extends keyof ClassificationFields>(
    key: K,
    value: ClassificationFields[K],
  ) {
    setDraft((current) => ({ ...current, [key]: value }))
    setFormError(null)
  }

  return (
    <section className="review-card" aria-labelledby="review-heading">
      <header className="review-header">
        <div>
          <p className="eyebrow">Human verification</p>
          <h2 id="review-heading">Classification review</h2>
          <p className="review-description">
            Review the original message and confirm or correct its classification.
          </p>
        </div>
        {queueState.kind === 'loaded' && (
          <span className="review-count">
            {queueState.items.length} pending
          </span>
        )}
      </header>

      {feedback && (
        <p className="review-feedback" role="status">
          {feedback}
        </p>
      )}

      {queueState.kind === 'loading' && (
        <p className="review-muted" role="status">
          Loading classifications for review…
        </p>
      )}

      {queueState.kind === 'unauthenticated' && (
        <p className="review-muted" role="status">
          Sign in with your Gmail account to review classifications.
        </p>
      )}

      {queueState.kind === 'error' && (
        <div className="review-error-panel">
          <p className="review-error" role="alert">
            {queueState.message}
          </p>
          <button
            className="button button--secondary"
            onClick={() => setReloadKey((value) => value + 1)}
            type="button"
          >
            Retry review queue
          </button>
        </div>
      )}

      {queueState.kind === 'loaded' && queueState.items.length === 0 && (
        <p className="review-muted" role="status">
          No classifications require review.
        </p>
      )}

      {queueState.kind === 'loaded' && queueState.items.length > 0 && (
        <div className="review-layout">
          <nav className="review-list" aria-label="Classifications to review">
            {queueState.items.map((item) => {
              const result = item.current_result
              const label = result?.company ?? 'Company needs review'
              return (
                <button
                  aria-pressed={item.id === selectedId}
                  className="review-list-item"
                  key={item.id}
                  onClick={() => {
                    setFeedback(null)
                    setSelectedId(item.id)
                  }}
                  type="button"
                >
                  <span className="review-list-item__title">{label}</span>
                  <span className="review-list-item__detail">
                    {result?.role ?? 'Role needs review'}
                  </span>
                  <span className="review-list-item__detail">
                    {formatTimestamp(item.received_at)}
                  </span>
                </button>
              )
            })}
          </nav>

          {selectedItem && (
            <article className="review-detail" aria-label="Selected review item">
              <section
                className="message-preview"
                aria-labelledby="preview-heading"
              >
                <h3 id="preview-heading">Original message</h3>
                {activePreviewState.kind === 'loading' && (
                  <p className="review-muted" role="status">
                    Loading message from Gmail…
                  </p>
                )}
                {activePreviewState.kind === 'error' && (
                  <div>
                    <p className="review-error" role="alert">
                      {previewErrorMessage(activePreviewState.code)}
                    </p>
                    {activePreviewState.code === 'reauthorization_required' && (
                      <a
                        className="button button--secondary"
                        href="/api/auth/google/start"
                      >
                        Reconnect Gmail
                      </a>
                    )}
                    <button
                      className="button button--secondary"
                      onClick={() => {
                        setProceedWithoutEvidenceId(null)
                        setPreviewReloadKey((value) => value + 1)
                      }}
                      type="button"
                    >
                      Retry preview
                    </button>
                    {!proceedingWithoutEvidence ? (
                      <button
                        className="button button--secondary"
                        onClick={() =>
                          setProceedWithoutEvidenceId(selectedItem.id)
                        }
                        type="button"
                      >
                        Proceed without message preview
                      </button>
                    ) : (
                      <p className="review-error" role="status">
                        You chose to proceed without the original message.
                      </p>
                    )}
                  </div>
                )}
                {activePreviewState.kind === 'loaded' && (
                  <>
                    <dl className="message-preview__metadata">
                      <div>
                        <dt>From</dt>
                        <dd>
                          {activePreviewState.preview.sender ?? 'Unknown sender'}
                        </dd>
                      </div>
                      <div>
                        <dt>Subject</dt>
                        <dd>
                          {activePreviewState.preview.subject ?? 'No subject'}
                        </dd>
                      </div>
                      <div>
                        <dt>Received</dt>
                        <dd>
                          <time
                            dateTime={activePreviewState.preview.received_at}
                          >
                            {formatTimestamp(
                              activePreviewState.preview.received_at,
                            )}
                          </time>
                        </dd>
                      </div>
                    </dl>
                    <pre className="message-preview__body">
                      {activePreviewState.preview.body_text ||
                        'This message has no readable text content.'}
                    </pre>
                  </>
                )}
              </section>

              <section
                className="classification-editor"
                aria-labelledby="editor-heading"
              >
                <h3 id="editor-heading">Classification</h3>
                {selectedItem.review_reasons.length > 0 && (
                  <p className="review-muted">
                    {selectedItem.review_reasons
                      .map(formatReviewReason)
                      .join(' ')}
                  </p>
                )}
                {selectedItem.ai_result?.confidence !== undefined && (
                  <p className="review-muted">
                    Model confidence:{' '}
                    {Math.round(selectedItem.ai_result.confidence * 100)}%
                  </p>
                )}
                <form
                  className="classification-form"
                  onSubmit={(event) => void saveCorrection(event)}
                >
                  <label className="review-checkbox">
                    <input
                      checked={draft.is_recruiting_related}
                      onChange={(event) =>
                        updateDraft(
                          'is_recruiting_related',
                          event.target.checked,
                        )
                      }
                      type="checkbox"
                    />
                    <span>This is a recruiting-related message</span>
                  </label>

                  {draft.is_recruiting_related && (
                    <>
                      <label className="review-field">
                        <span>Company</span>
                        <input
                          onChange={(event) =>
                            updateDraft('company', event.target.value)
                          }
                          value={draft.company ?? ''}
                        />
                      </label>
                      <label className="review-field">
                        <span>Role</span>
                        <input
                          onChange={(event) =>
                            updateDraft('role', event.target.value)
                          }
                          value={draft.role ?? ''}
                        />
                      </label>
                      <label className="review-field">
                        <span>Internship period</span>
                        <input
                          onChange={(event) =>
                            updateDraft('internship_period', event.target.value)
                          }
                          value={draft.internship_period ?? ''}
                        />
                      </label>
                      <label className="review-field">
                        <span>Recruiting event</span>
                        <select
                          onChange={(event) => {
                            const eventType = event.target.value
                            updateDraft(
                              'event_type',
                              isEventType(eventType) ? eventType : null,
                            )
                            if (eventType !== 'interview') {
                              updateDraft('interview_round', null)
                            }
                          }}
                          value={draft.event_type ?? ''}
                        >
                          <option value="">Choose an event</option>
                          {EVENT_TYPES.map((eventType) => (
                            <option key={eventType} value={eventType}>
                              {formatEvent(eventType)}
                            </option>
                          ))}
                        </select>
                      </label>
                      {draft.event_type === 'interview' && (
                        <label className="review-field">
                          <span>Interview round</span>
                          <input
                            min="1"
                            onChange={(event) =>
                              updateDraft(
                                'interview_round',
                                event.target.value === ''
                                  ? null
                                  : Number(event.target.value),
                              )
                            }
                            step="1"
                            type="number"
                            value={draft.interview_round ?? ''}
                          />
                        </label>
                      )}
                    </>
                  )}

                  {formError && (
                    <p className="review-error" role="alert">
                      {formError}
                    </p>
                  )}
                  <div className="review-actions">
                    {draft.is_recruiting_related &&
                      Boolean(draft.company?.trim()) &&
                      (!draft.role?.trim() ||
                        !draft.internship_period?.trim()) && (
                        <button
                          className="button button--secondary"
                          disabled={
                            saving ||
                            (!previewLoaded && !proceedingWithoutEvidence)
                          }
                          onClick={() =>
                            void saveCorrection(undefined, true)
                          }
                          type="button"
                        >
                          {proceedingWithoutEvidence
                            ? 'Save incomplete without preview'
                            : 'Confirm incomplete application'}
                        </button>
                      )}
                    <button
                      className="button button--primary"
                      disabled={
                        saving ||
                        (!previewLoaded && !proceedingWithoutEvidence)
                      }
                      type="submit"
                    >
                      {saving
                        ? 'Saving…'
                        : proceedingWithoutEvidence
                          ? draft.is_recruiting_related
                            ? 'Save without preview'
                            : 'Confirm not recruiting without preview'
                          : draft.is_recruiting_related
                            ? 'Confirm / save correction'
                            : 'Confirm as not recruiting'}
                    </button>
                  </div>
                </form>
              </section>
            </article>
          )}
        </div>
      )}
    </section>
  )
}
