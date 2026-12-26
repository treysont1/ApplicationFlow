import { formatTimestamp, isEmailMode } from './applicationTypes'
import type { Application, EmailMode } from './applicationTypes'

type ApplicationManagementProps = {
  application: Application
  applications: Application[]
  busy: boolean
  mergeSourceId: string
  onMergeSourceChange: (sourceId: string) => void
  onRequestMerge: (sourceId: string) => void
  emailModes: Record<string, EmailMode>
  onEmailModeChange: (emailId: string, mode: EmailMode) => void
  splitCompany: string
  onSplitCompanyChange: (value: string) => void
  splitRole: string
  onSplitRoleChange: (value: string) => void
  splitPeriod: string
  onSplitPeriodChange: (value: string) => void
  onSplit: () => void
}

export default function ApplicationManagement({
  application,
  applications,
  busy,
  mergeSourceId,
  onMergeSourceChange,
  onRequestMerge,
  emailModes,
  onEmailModeChange,
  splitCompany,
  onSplitCompanyChange,
  splitRole,
  onSplitRoleChange,
  splitPeriod,
  onSplitPeriodChange,
  onSplit,
}: ApplicationManagementProps) {
  return (
    <>
      {application.possible_matches.length > 0 && (
        <section className="application-tools">
          <h3>Possible duplicate applications</h3>
          <p className="applications-muted">
            Similarity is a suggestion only. Review details before merging.
          </p>
          {application.possible_matches.map((match) => (
            <div className="possible-match" key={match.application_id}>
              <span>
                {match.company} · {match.role} · {match.internship_period} (
                {Math.round(match.similarity * 100)}%)
              </span>
              <button
                className="button button--secondary"
                disabled={busy}
                onClick={() => onRequestMerge(match.application_id)}
                type="button"
              >
                Merge into this application
              </button>
            </div>
          ))}
        </section>
      )}

      <section className="application-tools">
        <h3>Manual merge</h3>
        <label className="application-field">
          <span>Merge another application into this one</span>
          <select
            onChange={(event) => onMergeSourceChange(event.target.value)}
            value={mergeSourceId}
          >
            <option value="">Choose an application</option>
            {applications
              .filter((item) => item.id !== application.id)
              .map((item) => (
                <option key={item.id} value={item.id}>
                  {item.company} · {item.role ?? 'Role unknown'} ·{' '}
                  {item.internship_period ?? 'Period unknown'}
                </option>
              ))}
          </select>
        </label>
        <button
          className="button button--secondary"
          disabled={busy || !mergeSourceId}
          onClick={() => onRequestMerge(mergeSourceId)}
          type="button"
        >
          Merge selected into this application
        </button>
      </section>

      <section className="application-tools">
        <h3>Split or link messages</h3>
        <p className="applications-muted">
          Move a message to a new application, or link it to both when it
          explicitly describes multiple applications.
        </p>
        <div className="application-message-list">
          {application.emails?.map((email) => (
            <label className="application-message" key={email.id}>
              <span>{formatTimestamp(email.received_at)}</span>
              <span className="application-message-origin">
                {email.link_origin}
              </span>
              <select
                aria-label={`Action for message received ${formatTimestamp(email.received_at)}`}
                onChange={(event) => {
                  const mode = event.target.value
                  if (isEmailMode(mode)) {
                    onEmailModeChange(email.id, mode)
                  }
                }}
                value={emailModes[email.id] ?? 'keep'}
              >
                <option value="keep">Keep linked here</option>
                <option value="move">Move to new application</option>
                <option value="also_link">Link to both applications</option>
              </select>
            </label>
          ))}
        </div>
        <div className="application-split-fields">
          <label className="application-field">
            <span>Company</span>
            <input
              onChange={(event) => onSplitCompanyChange(event.target.value)}
              value={splitCompany}
            />
          </label>
          <label className="application-field">
            <span>Role (optional for incomplete applications)</span>
            <input
              onChange={(event) => onSplitRoleChange(event.target.value)}
              value={splitRole}
            />
          </label>
          <label className="application-field">
            <span>Internship period (optional)</span>
            <input
              onChange={(event) => onSplitPeriodChange(event.target.value)}
              value={splitPeriod}
            />
          </label>
        </div>
        <button
          className="button button--primary"
          disabled={
            busy || !Object.values(emailModes).some((mode) => mode !== 'keep')
          }
          onClick={onSplit}
          type="button"
        >
          Create application from selected messages
        </button>
      </section>
    </>
  )
}
