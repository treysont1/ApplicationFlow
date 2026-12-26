import type { Dispatch, SetStateAction } from 'react'
import {
  formatEvent,
  formatTimestamp,
  isEventType,
} from './applicationTypes'
import type { Application, EventDraft, EventType } from './applicationTypes'

type ApplicationEventHistoryProps = {
  application: Application
  busy: boolean
  eventTypes: readonly EventType[]
  eventDrafts: Record<string, EventDraft>
  setEventDrafts: Dispatch<SetStateAction<Record<string, EventDraft>>>
  onCorrect: (eventId: string, retract: boolean) => void
}

export default function ApplicationEventHistory({
  application,
  busy,
  eventTypes,
  eventDrafts,
  setEventDrafts,
  onCorrect,
}: ApplicationEventHistoryProps) {
  return (
    <section className="application-tools">
      <h3>Event history</h3>
      {application.events.length === 0 && (
        <p className="applications-muted">No events recorded.</p>
      )}
      <ol className="application-event-list">
        {application.events.map((event) => {
          const draft = eventDrafts[event.id]
          return (
            <li
              className={
                event.is_superseded
                  ? 'application-event application-event--superseded'
                  : 'application-event'
              }
              key={event.id}
            >
              <p>
                {event.event_action === 'retract'
                  ? 'Event retraction'
                  : formatEvent(event.event_type)}
                {event.event_type === 'interview' &&
                event.interview_round !== null
                  ? ` · Round ${event.interview_round}`
                  : ''}
                {event.is_superseded ? ' · Superseded' : ''}
              </p>
              {event.occurred_at && (
                <time dateTime={event.occurred_at}>
                  {formatTimestamp(event.occurred_at)}
                </time>
              )}
              {!event.is_superseded &&
                event.event_action === 'record' &&
                event.event_type !== null &&
                draft && (
                  <div className="event-correction-fields">
                    <label className="application-field">
                      <span>Event</span>
                      <select
                        onChange={(change) => {
                          const eventType = change.target.value
                          if (!isEventType(eventType)) {
                            return
                          }
                          setEventDrafts((current) => ({
                            ...current,
                            [event.id]: {
                              ...draft,
                              event_type: eventType,
                              interview_round:
                                eventType === 'interview'
                                  ? draft.interview_round ?? 1
                                  : null,
                            },
                          }))
                        }}
                        value={draft.event_type}
                      >
                        {eventTypes.map((eventType) => (
                          <option key={eventType} value={eventType}>
                            {formatEvent(eventType)}
                          </option>
                        ))}
                      </select>
                    </label>
                    {draft.event_type === 'interview' && (
                      <label className="application-field">
                        <span>Interview round</span>
                        <input
                          min="1"
                          onChange={(change) =>
                            setEventDrafts((current) => ({
                              ...current,
                              [event.id]: {
                                ...draft,
                                interview_round:
                                  change.target.value === ''
                                    ? null
                                    : Number(change.target.value),
                              },
                            }))
                          }
                          type="number"
                          value={draft.interview_round ?? ''}
                        />
                      </label>
                    )}
                    <label className="application-field">
                      <span>Occurred at</span>
                      <input
                        onChange={(change) =>
                          setEventDrafts((current) => ({
                            ...current,
                            [event.id]: {
                              ...draft,
                              occurred_at: change.target.value,
                            },
                          }))
                        }
                        type="datetime-local"
                        value={draft.occurred_at}
                      />
                    </label>
                    <div className="application-actions">
                      <button
                        className="button button--secondary"
                        disabled={
                          busy ||
                          (draft.event_type === 'interview' &&
                            (draft.interview_round === null ||
                              draft.interview_round < 1))
                        }
                        onClick={() => onCorrect(event.id, false)}
                        type="button"
                      >
                        Save replacement
                      </button>
                      <button
                        className="button button--secondary"
                        disabled={busy}
                        onClick={() => onCorrect(event.id, true)}
                        type="button"
                      >
                        Retract event
                      </button>
                    </div>
                  </div>
                )}
            </li>
          )
        })}
      </ol>
    </section>
  )
}
