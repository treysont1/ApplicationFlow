import { useEffect, useState } from 'react'
import AnalyticsDashboard from './components/AnalyticsDashboard'
import ApplicationsPanel from './components/ApplicationsPanel'
import GmailSyncPanel from './components/GmailSyncPanel'
import ReviewQueue from './components/ReviewQueue'
import './App.css'

type HealthResponse = {
  status: 'ok'
}

type HealthState =
  | { kind: 'loading' }
  | { kind: 'healthy' }
  | { kind: 'error'; message: string }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isHealthResponse(value: unknown): value is HealthResponse {
  return isRecord(value) && value.status === 'ok'
}

function App() {
  const [health, setHealth] = useState<HealthState>({ kind: 'loading' })
  const [dataRefreshKey, setDataRefreshKey] = useState(0)

  useEffect(() => {
    const controller = new AbortController()

    async function checkBackend() {
      try {
        const response = await fetch('/api/health', {
          signal: controller.signal,
        })

        if (!response.ok) {
          throw new Error(`Backend returned HTTP ${response.status}`)
        }

        const body: unknown = await response.json()
        if (!isHealthResponse(body)) {
          throw new Error('Backend returned an unexpected health response')
        }

        setHealth({ kind: 'healthy' })
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        setHealth({
          kind: 'error',
          message:
            error instanceof Error ? error.message : 'Unable to reach backend',
        })
      }
    }

    void checkBackend()
    return () => controller.abort()
  }, [])

  return (
    <main className="app-shell">
      <header className="app-header">
        <p className="eyebrow">Internship application tracker</p>
        <h1>ApplicationFlow</h1>
        <p className="intro">
          Your recruiting progress, organized in one place.
        </p>
      </header>

      <section className="service-card" aria-labelledby="service-heading">
        <div>
          <h2 id="service-heading">Backend connection</h2>
          <p>Development API health check</p>
        </div>
        <p
          className={`service-status service-status--${health.kind}`}
          role="status"
          aria-live="polite"
        >
          {health.kind === 'loading' && 'Checking…'}
          {health.kind === 'healthy' && 'Connected'}
          {health.kind === 'error' && health.message}
        </p>
      </section>

      <GmailSyncPanel
        onSyncCompleted={() =>
          setDataRefreshKey((current) => current + 1)
        }
      />
      <ReviewQueue
        onReviewSaved={() =>
          setDataRefreshKey((current) => current + 1)
        }
        refreshKey={dataRefreshKey}
      />
      <AnalyticsDashboard refreshKey={dataRefreshKey} />
      <ApplicationsPanel refreshKey={dataRefreshKey} />
    </main>
  )
}

export default App
