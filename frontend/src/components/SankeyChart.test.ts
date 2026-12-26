import { cleanup, render, screen, within } from '@testing-library/react'
import { createElement } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SankeyChart, { buildSankeyFlows, sankeyStageColor } from './SankeyChart'
import type { SankeyPath } from './analyticsTypes'

vi.mock('chart.js', () => {
  class MockChart {
    static register = vi.fn()

    destroy = vi.fn()
  }

  return {
    Chart: MockChart,
    Legend: {},
    LinearScale: {},
    Tooltip: {},
  }
})

vi.mock('chartjs-chart-sankey', () => ({
  Flow: {},
  NodeElement: {},
  SankeyController: {},
}))

function path(
  stages: string[],
  applicationCount: number,
  noActiveEventCount = 0,
): SankeyPath {
  return {
    stages,
    application_count: applicationCount,
    incomplete_count: 0,
    no_active_event_count: noActiveEventCount,
  }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('buildSankeyFlows', () => {
  it('labels stage counts and omits routine stages', () => {
    const result = buildSankeyFlows([
      path(
        [
          'application_received',
          'under_review',
          'online_assessment',
          'interview_round_1',
          'offer',
        ],
        2,
      ),
      path(
        [
          'application_received',
          'under_review',
          'online_assessment',
          'interview_round_1',
          'offer',
        ],
        3,
      ),
    ])

    expect(result.flows).toEqual([
      {
        from: '__applications__',
        to: 'online_assessment',
        flow: 5,
      },
      {
        from: 'online_assessment',
        to: 'interview_round_1',
        flow: 5,
      },
      {
        from: 'interview_round_1',
        to: 'offer',
        flow: 5,
      },
    ])
    expect(result.labels).toMatchObject({
      __applications__: 'Applications\n5',
      online_assessment: 'Online Assessment\n5',
      interview_round_1: 'R1\n5',
      offer: 'Offer\n5',
    })
    expect(result.labels).not.toHaveProperty('application_received')
    expect(result.labels).not.toHaveProperty('under_review')
  })

  it('groups unprogressed applications under No Response', () => {
    const result = buildSankeyFlows([
      path(['application_received'], 4, 4),
      path(['needs_review'], 2),
    ])

    expect(result.flows).toEqual([
      {
        from: '__applications__',
        to: '__no_response__',
        flow: 4,
      },
      {
        from: '__applications__',
        to: 'needs_review',
        flow: 2,
      },
    ])
    expect(result.labels).toMatchObject({
      __applications__: 'Applications\n6',
      __no_response__: 'No Response\n4',
      needs_review: 'Needs Review\n2',
    })
  })

  it('does not invent omitted event stages', () => {
    const result = buildSankeyFlows([
      path(
        [
          'application_received',
          'under_review',
          'online_assessment',
          'offer',
        ],
        1,
      ),
    ])

    expect(result.flows).toEqual([
      {
        from: '__applications__',
        to: 'online_assessment',
        flow: 1,
      },
      {
        from: 'online_assessment',
        to: 'offer',
        flow: 1,
      },
    ])
    expect(result.labels).not.toHaveProperty('interview_round_1')
  })

  it('counts a stage once per application even when its path revisits it', () => {
    const result = buildSankeyFlows([
      path(
        ['online_assessment', 'interview_round_1', 'online_assessment'],
        2,
      ),
    ])

    expect(result.labels.online_assessment).toBe('Online Assessment\n2')
    expect(result.flows).toEqual([
      {
        from: '__applications__',
        to: 'online_assessment',
        flow: 2,
      },
      {
        from: 'online_assessment',
        to: 'interview_round_1',
        flow: 2,
      },
      {
        from: 'interview_round_1',
        to: 'online_assessment',
        flow: 2,
      },
    ])
  })
})

describe('SankeyChart accessible summary', () => {
  it('exposes stage names and application counts in a screen-reader table', () => {
    class MockResizeObserver {
      constructor(_callback: ResizeObserverCallback) {}

      observe() {}

      disconnect() {}
    }
    vi.stubGlobal('ResizeObserver', MockResizeObserver)

    render(
      createElement(SankeyChart, {
        paths: [
          path(['application_received', 'interview_round_1', 'offer'], 3),
        ],
      }),
    )

    const table = screen.getByRole('table', {
      name: 'Applications at each stage',
    })
    expect(
      within(table).getByRole('row', { name: 'R1 3' }),
    ).toBeTruthy()
    expect(
      within(table).getByRole('row', { name: 'Offer 3' }),
    ).toBeTruthy()
  })
})

describe('sankeyStageColor', () => {
  it('assigns different colors to separate stages and interview rounds', () => {
    expect(sankeyStageColor('online_assessment')).not.toBe(
      sankeyStageColor('rejected'),
    )
    expect(sankeyStageColor('__applications__')).not.toBe(
      sankeyStageColor('__no_response__'),
    )
    expect(sankeyStageColor('interview_round_1')).not.toBe(
      sankeyStageColor('interview_round_2'),
    )
  })
})
