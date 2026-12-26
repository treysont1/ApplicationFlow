import { isRecord } from './applicationTypes'

export type AnalyticsMetric = {
  numerator: number
  denominator: number
  rate: number | null
}

export type SankeyPath = {
  stages: string[]
  application_count: number
  incomplete_count: number
  no_active_event_count: number
}

export type AnalyticsResult = {
  application_count: number
  eventless_application_count: number
  metrics: {
    application_to_interview: AnalyticsMetric
    interview_to_offer: AnalyticsMetric
    application_to_offer: AnalyticsMetric
    application_to_rejection: AnalyticsMetric
  }
  sankey_paths: SankeyPath[]
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
}

function isAnalyticsMetric(value: unknown): value is AnalyticsMetric {
  if (
    !isRecord(value) ||
    !isNonNegativeInteger(value.numerator) ||
    !isNonNegativeInteger(value.denominator) ||
    value.numerator > value.denominator
  ) {
    return false
  }
  if (value.denominator === 0) {
    return value.rate === null
  }
  return (
    typeof value.rate === 'number' &&
    Number.isFinite(value.rate) &&
    Math.abs(value.rate - value.numerator / value.denominator) < 1e-12
  )
}

function isSankeyPath(value: unknown): value is SankeyPath {
  return (
    isRecord(value) &&
    Array.isArray(value.stages) &&
    value.stages.length > 0 &&
    value.stages.every((stage) => typeof stage === 'string') &&
    isNonNegativeInteger(value.application_count) &&
    isNonNegativeInteger(value.incomplete_count) &&
    isNonNegativeInteger(value.no_active_event_count)
  )
}

export function isAnalyticsResponse(
  value: unknown,
): value is { analytics: AnalyticsResult } {
  if (!isRecord(value) || !isRecord(value.analytics)) {
    return false
  }
  const analytics = value.analytics
  if (
    !isNonNegativeInteger(analytics.application_count) ||
    !isNonNegativeInteger(analytics.eventless_application_count) ||
    !isRecord(analytics.metrics) ||
    !Array.isArray(analytics.sankey_paths)
  ) {
    return false
  }

  const metrics = analytics.metrics
  return (
    isAnalyticsMetric(metrics.application_to_interview) &&
    isAnalyticsMetric(metrics.interview_to_offer) &&
    isAnalyticsMetric(metrics.application_to_offer) &&
    isAnalyticsMetric(metrics.application_to_rejection) &&
    analytics.sankey_paths.every(isSankeyPath)
  )
}
