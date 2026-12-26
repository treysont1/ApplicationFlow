import { useEffect, useMemo, useRef, useState } from 'react'
import { Chart, Legend, LinearScale, Tooltip } from 'chart.js'
import {
  Flow,
  NodeElement,
  SankeyController,
} from 'chartjs-chart-sankey'
import type { SankeyDataPoint } from 'chartjs-chart-sankey'
import { formatEvent, isRecord } from './applicationTypes'
import type { SankeyPath } from './analyticsTypes'
import './SankeyChart.css'

const APPLICATIONS_NODE = '__applications__'
const NO_RESPONSE_NODE = '__no_response__'
const INTERVIEW_COLORS = [
  '#264653',
  '#457b9d',
  '#5a67d8',
  '#006d77',
  '#3a86ff',
  '#6d597a',
  '#2a7886',
  '#7b2cbf',
]
const STAGE_COLORS: Record<string, string> = {
  [APPLICATIONS_NODE]: '#858585',
  online_assessment: '#f4a261',
  rejected: '#e63946',
  offer: '#52b788',
  withdrawn: '#c77dff',
  needs_review: '#555b6e',
  [NO_RESPONSE_NODE]: '#cc79a7',
}

type SankeyStageSummary = {
  id: string
  label: string
  applicationCount: number
}

Chart.register(LinearScale, Legend, Tooltip, SankeyController, Flow, NodeElement)

function stageLabel(stage: string): string {
  if (stage === NO_RESPONSE_NODE) {
    return 'No Response'
  }
  const interviewMatch = /^interview_round_(\d+)$/.exec(stage)
  if (interviewMatch !== null) {
    return `R${interviewMatch[1]}`
  }
  return formatEvent(stage)
}

export function sankeyStageColor(stage: string): string {
  const fixedColor = STAGE_COLORS[stage]
  if (fixedColor !== undefined) {
    return fixedColor
  }
  const interviewMatch = /^interview_round_(\d+)$/.exec(stage)
  if (interviewMatch !== null) {
    const round = Number(interviewMatch[1])
    if (Number.isInteger(round) && round > 0) {
      return INTERVIEW_COLORS[(round - 1) % INTERVIEW_COLORS.length]
    }
  }
  return '#858585'
}

export function buildSankeyFlows(paths: SankeyPath[]): {
  flows: SankeyDataPoint[]
  labels: Record<string, string>
  stageSummaries: SankeyStageSummary[]
} {
  const flowCounts = new Map<string, SankeyDataPoint>()
  const stageCounts = new Map<string, number>()
  let applicationCount = 0

  function addFlow(from: string, to: string, count: number) {
    const key = `${from}\u0000${to}`
    const existing = flowCounts.get(key)
    if (existing === undefined) {
      flowCounts.set(key, { from, to, flow: count })
    } else {
      existing.flow += count
    }
  }

  for (const path of paths) {
    const count = path.application_count
    applicationCount += count
    const visibleStages = path.stages.filter(
      (stage) =>
        stage !== 'application_received' && stage !== 'under_review',
    )
    const stages =
      visibleStages.length > 0 ? visibleStages : [NO_RESPONSE_NODE]

    for (const stage of new Set(stages)) {
      stageCounts.set(stage, (stageCounts.get(stage) ?? 0) + count)
    }

    const pathEdges = new Set<string>()
    let from = APPLICATIONS_NODE
    for (const to of stages) {
      const edgeKey = `${from}\u0000${to}`
      if (!pathEdges.has(edgeKey)) {
        addFlow(from, to, count)
        pathEdges.add(edgeKey)
      }
      from = to
    }
  }

  const stageSummaries: SankeyStageSummary[] = [
    {
      id: APPLICATIONS_NODE,
      label: 'Applications',
      applicationCount,
    },
  ]
  for (const [stage, count] of stageCounts) {
    stageSummaries.push({
      id: stage,
      label: stageLabel(stage),
      applicationCount: count,
    })
  }

  const labels = Object.fromEntries(
    stageSummaries.map(({ id, label, applicationCount }) => [
      id,
      `${label}\n${applicationCount}`,
    ]),
  )

  return { flows: [...flowCounts.values()], labels, stageSummaries }
}

type SankeyChartProps = {
  paths: SankeyPath[]
}

export default function SankeyChart({ paths }: SankeyChartProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const viewportRef = useRef<HTMLDivElement>(null)
  const [compact, setCompact] = useState(false)
  const { flows, labels, stageSummaries } = useMemo(
    () => buildSankeyFlows(paths),
    [paths],
  )

  useEffect(() => {
    const viewport = viewportRef.current
    if (viewport === null) {
      return
    }

    const resizeObserver = new ResizeObserver(() => {
      setCompact(viewport.clientWidth < 560)
    })
    resizeObserver.observe(viewport)
    setCompact(viewport.clientWidth < 560)
    return () => resizeObserver.disconnect()
  }, [])

  useEffect(() => {
    const canvas = canvasRef.current
    if (canvas === null || flows.length === 0) {
      return
    }

    const chart = new Chart(canvas, {
      type: 'sankey',
      data: {
        datasets: [
          {
            label: 'Applications',
            data: flows,
            labels,
            colorFrom: (context) => sankeyStageColor(context.raw.from),
            colorTo: (context) => sankeyStageColor(context.raw.to),
            colorMode: 'from',
            alpha: 1,
            nodeWidth: 18,
            nodePadding: 14,
            size: 'max',
            nodeLabels: {
              backgroundColor: '#fff',
              borderRadius: 2,
              color: '#20352a',
              font: { size: compact ? 10 : 11 },
              padding: 3,
              position: 'top',
            },
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        layout: {
          padding: { top: 36, right: 110, bottom: 32, left: 110 },
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (context) => {
                if (
                  !isRecord(context.raw) ||
                  typeof context.raw.flow !== 'number'
                ) {
                  return context.label || 'Application stage'
                }
                const count = context.raw.flow
                return `${count} ${count === 1 ? 'application' : 'applications'}`
              },
            },
          },
        },
      },
    })

    return () => chart.destroy()
  }, [compact, flows, labels])

  return (
    <>
      <p className="analytics-sankey-hint">
        Scroll horizontally to follow the flow.
      </p>
      <div
        ref={viewportRef}
        className="analytics-sankey-viewport"
        role="region"
        aria-label="Application flow diagram"
        tabIndex={0}
      >
        <div
          className="analytics-sankey-chart"
          style={{ width: compact ? '900px' : '100%' }}
        >
          <canvas
            ref={canvasRef}
            role="img"
            aria-label="Sankey diagram of application progression"
          />
        </div>
        <table className="analytics-sankey-accessible-data">
          <caption>Applications at each stage</caption>
          <thead>
            <tr>
              <th scope="col">Stage</th>
              <th scope="col">Applications</th>
            </tr>
          </thead>
          <tbody>
            {stageSummaries.map((stage) => (
              <tr key={stage.id}>
                <th scope="row">{stage.label}</th>
                <td>{stage.applicationCount}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
