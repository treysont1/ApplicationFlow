export const EVENT_TYPES = [
  'application_received',
  'under_review',
  'online_assessment',
  'interview',
  'rejected',
  'offer',
  'withdrawn',
] as const

export type EventType = (typeof EVENT_TYPES)[number]
export type EmailMode = 'keep' | 'move' | 'also_link'

export type ApplicationEvent = {
  id: string
  event_type: EventType | null
  interview_round: number | null
  occurred_at: string | null
  event_action: 'record' | 'retract'
  origin: 'classification' | 'manual'
  supersedes_event_id: string | null
  is_superseded: boolean
}

export type PossibleMatch = {
  application_id: string
  company: string
  role: string
  internship_period: string
  similarity: number
}

export type ApplicationEmail = {
  id: string
  received_at: string
  link_origin: 'classification' | 'manual'
}

export type Application = {
  id: string
  company_id: string
  company: string
  role: string | null
  internship_period: string | null
  is_incomplete: boolean
  current_status: EventType | null
  data_quality_issues: string[]
  possible_matches: PossibleMatch[]
  events: ApplicationEvent[]
  emails?: ApplicationEmail[]
}

export type EventDraft = {
  event_type: EventType
  interview_round: number | null
  occurred_at: string
}

export type ApplicationListResponse = {
  applications: Application[]
  event_types: EventType[]
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

export function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === 'string'
}

export function isEventType(value: unknown): value is EventType {
  return (
    typeof value === 'string' &&
    EVENT_TYPES.some((eventType) => eventType === value)
  )
}

export function isEmailMode(value: string): value is EmailMode {
  return value === 'keep' || value === 'move' || value === 'also_link'
}

export function isApplicationEvent(value: unknown): value is ApplicationEvent {
  return (
    isRecord(value) &&
    typeof value.id === 'string' &&
    (value.event_type === null || isEventType(value.event_type)) &&
    (value.interview_round === null ||
      (typeof value.interview_round === 'number' &&
        Number.isInteger(value.interview_round) &&
        value.interview_round > 0)) &&
    isNullableString(value.occurred_at) &&
    (value.event_action === 'record' || value.event_action === 'retract') &&
    (value.origin === 'classification' || value.origin === 'manual') &&
    isNullableString(value.supersedes_event_id) &&
    typeof value.is_superseded === 'boolean'
  )
}

export function isPossibleMatch(value: unknown): value is PossibleMatch {
  return (
    isRecord(value) &&
    typeof value.application_id === 'string' &&
    typeof value.company === 'string' &&
    typeof value.role === 'string' &&
    typeof value.internship_period === 'string' &&
    typeof value.similarity === 'number'
  )
}

export function isApplicationEmail(value: unknown): value is ApplicationEmail {
  return (
    isRecord(value) &&
    typeof value.id === 'string' &&
    typeof value.received_at === 'string' &&
    (value.link_origin === 'classification' || value.link_origin === 'manual')
  )
}

export function isApplication(value: unknown): value is Application {
  return (
    isRecord(value) &&
    typeof value.id === 'string' &&
    typeof value.company_id === 'string' &&
    typeof value.company === 'string' &&
    isNullableString(value.role) &&
    isNullableString(value.internship_period) &&
    typeof value.is_incomplete === 'boolean' &&
    (value.current_status === null || isEventType(value.current_status)) &&
    Array.isArray(value.data_quality_issues) &&
    value.data_quality_issues.every((item) => typeof item === 'string') &&
    Array.isArray(value.possible_matches) &&
    value.possible_matches.every(isPossibleMatch) &&
    Array.isArray(value.events) &&
    value.events.every(isApplicationEvent) &&
    (value.emails === undefined ||
      (Array.isArray(value.emails) && value.emails.every(isApplicationEmail)))
  )
}

export function isApplicationList(
  value: unknown,
): value is ApplicationListResponse {
  return (
    isRecord(value) &&
    Array.isArray(value.applications) &&
    value.applications.every(isApplication) &&
    Array.isArray(value.event_types) &&
    value.event_types.length === EVENT_TYPES.length &&
    value.event_types.every(
      (eventType, index) => eventType === EVENT_TYPES[index],
    )
  )
}

export function isApplicationDetail(
  value: unknown,
): value is { application: Application } {
  return (
    isRecord(value) &&
    isApplication(value.application) &&
    Array.isArray(value.application.emails)
  )
}

export function formatEvent(value: string | null): string {
  if (value === null) {
    return 'No current status'
  }
  return value
    .split('_')
    .map((part) => part[0].toUpperCase() + part.slice(1))
    .join(' ')
}

export function formatTimestamp(value: string): string {
  const timestamp = new Date(value)
  return Number.isNaN(timestamp.getTime())
    ? value
    : timestamp.toLocaleString()
}

export function localDateTime(value: string | null): string {
  if (value === null) {
    return ''
  }
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return ''
  }
  const adjusted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  return adjusted.toISOString().slice(0, 16)
}
