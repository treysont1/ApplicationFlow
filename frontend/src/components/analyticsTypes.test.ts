import { describe, expect, it } from 'vitest'
import { isAnalyticsResponse } from './analyticsTypes'

function response(
  metric: { numerator: number; denominator: number; rate: number | null },
) {
  return {
    analytics: {
      application_count: 1,
      eventless_application_count: 0,
      metrics: {
        application_to_interview: metric,
        interview_to_offer: metric,
        application_to_offer: metric,
        application_to_rejection: metric,
      },
      sankey_paths: [],
    },
  }
}

describe('isAnalyticsResponse', () => {
  it('accepts metrics whose rates match their counts', () => {
    expect(
      isAnalyticsResponse(
        response({ numerator: 1, denominator: 2, rate: 0.5 }),
      ),
    ).toBe(true)
  })

  it('rejects rates inconsistent with their counts', () => {
    expect(
      isAnalyticsResponse(
        response({ numerator: 1, denominator: 2, rate: 0.75 }),
      ),
    ).toBe(false)
    expect(
      isAnalyticsResponse(
        response({ numerator: 1, denominator: 2, rate: null }),
      ),
    ).toBe(false)
  })

  it('rejects impossible counts and non-null rates for empty denominators', () => {
    expect(
      isAnalyticsResponse(
        response({ numerator: 2, denominator: 1, rate: 1 }),
      ),
    ).toBe(false)
    expect(
      isAnalyticsResponse(
        response({ numerator: 0, denominator: 0, rate: 0 }),
      ),
    ).toBe(false)
  })
})
