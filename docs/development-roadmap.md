# ApplicationFlow Development Roadmap

## Delivery principles

- Deliver a usable, narrow vertical slice at each stage.
- Keep domain behavior out of Flask route handlers.
- Validate all structured model output and preserve human decisions.
- Make Gmail processing idempotent and read-only.
- Add infrastructure only when a demonstrated requirement justifies it.
- Resolve the open decisions listed below before implementing the affected behavior.

## Phase 1: Project foundation

- Establish React/TypeScript and Flask application entry points.
- Configure SQLite and SQLAlchemy for the single-user MVP; keep PostgreSQL as
  a future option if expansion requires it.
- Add database migrations and local configuration conventions.
- Define API and error-response patterns.
- Establish backend and frontend test commands.
- Keep secrets and user data out of source control and logs.

**Exit condition:** application shells run, configuration is externalized, and database migration/test setup is usable.

## Phase 2: Google OAuth and manual Gmail synchronization

- Implement connection to one Gmail identity per user with read-only scope.
- Handle OAuth state, token expiry, revocation, and explicit failures.
- Retrieve messages using a six-month default lookback.
- Allow a user-selected lookback up to 24 months and require confirmation for periods longer than the default.
- Persist only Gmail message ID and received timestamp; process message content transiently.
- Deduplicate repeated and overlapping syncs.
- Persist page progress and recover runs left without progress for more than 60 minutes.
- Report sync progress and failures sufficiently for the user to retry.

**Exit condition:** a user can manually sync relevant messages without modifying Gmail or creating duplicate persisted email records.

## Phase 3: Classification and review

- Define the extraction schema for recruiting relevance and company, role, internship period, and event associations.
- Keep structured extraction behind the provider adapter boundary and use the selected local MLX-LM runtime. Do not send email text to a hosted provider unless its privacy and data-handling terms are approved.
- Validate output shape and values before use.
- Apply the fixed `0.80` confidence threshold and validate required fields. All model results currently require human review, including complete high-confidence and non-recruiting results. Keep automatic acceptance disabled pending a new untouched evaluation and a later product decision.
- Preserve AI output and human correction, with correction authoritative.
- Keep incomplete as a review/data-quality state, separate from recruiting status. Provide a review queue with on-demand plain-text Gmail previews and actions to confirm, correct, or mark a message non-recruiting; require an explicit choice to proceed if the preview is unavailable. Do not persist or log message bodies.

**Exit condition:** every model result can be reviewed against its original message; human confirmation, correction, or non-recruiting decisions persist and remain authoritative after later synchronization.

## Phase 4: Application grouping and event history

- Group complete identities by normalized company + role + internship period. Exact matches group automatically; incomplete confirmed applications remain separate per source email.
- Show fuzzy matches at or above the `0.85` average normalized-identity similarity threshold as suggestions only.
- Provide manual merge and split controls. Allow a message to link to multiple applications only when the user explicitly confirms that it describes multiple positions or internship periods.
- Persist recruiting event history with numbered interview rounds.
- Expect recorded nonterminal events in the order application received → under review → online assessment → interview rounds in ascending order. Flag conflicting timestamps for human correction; do not silently alter dates or reorder events.
- Initialize event timestamps from Gmail received time. Append replacement/retraction events that supersede earlier rows; retain superseded history.
- Derive current status from active events, display the most advanced status when chronology conflicts, and flag the history. Conflicting terminal outcomes have no canonical status.
- Treat rejection, offer, and withdrawal as terminal events that may occur at any point; represent a new position or internship period as a new application.
- Ensure reprocessing respects human corrections and does not duplicate events.
- Flag duplicate active events from the same source email after an application merge for review.

**Exit condition:** users can inspect applications and histories, manually merge/split applications, correct/retract events, and see data-quality conflicts without duplicate records on reprocessing.

## Phase 5: Analytics and Sankey visualization

- Implement filters for application date range, company, and current status.
- Calculate unique-application application-to-interview and interview-to-offer conversions.
- Exclude incomplete applications from conversion calculations.
- Build the Sankey representation from defined lifecycle events.
- Do not include “ghosted” in the MVP.
- Set the date-cohort definition and any separate offer/rejection rate denominators before implementing those calculations.

**Exit condition:** chart and displayed metrics agree with tested aggregation rules and selected filters.

## Phase 6: MVP hardening

- Test retries, overlapping sync windows, provider failures, and revoked credentials.
- Review privacy boundaries, secret handling, and access checks.
- Add useful non-sensitive operational logging.
- Verify database constraints and migration behavior.
- Exercise SQLite write contention, overlapping synchronization, and stale-run recovery. Reassess PostgreSQL before adding multiple app instances or materially increasing concurrent writes.
- Add a small end-to-end test for connect → sync → review → application history → analytics.

Do not add account deletion, background queues, Gmail push notifications, real-time sync, or multi-user collaboration as MVP requirements. Revisit them only when product needs are established.

## Decisions to settle before affected phases

1. Date cohort semantics and definitions for any additional outcome rates.

## Testing strategy

### Backend unit tests

- Structured extraction validation, confidence, and required-field review decisions.
- Application identity/grouping, including missing or ambiguous fields.
- Event ordering, timestamp-conflict review, terminal event behavior, interview round handling, and current-status derivation.
- Default single-application email links and explicitly multi-application emails.
- Human corrections followed by reprocessing.
- Idempotency for repeated and overlapping Gmail syncs.
- Analytics cohort membership, unique application counts, filters, and incomplete exclusion.

### Backend integration tests

- Flask endpoints and authorization boundaries.
- SQLAlchemy persistence, constraints, and migrations against SQLite for the MVP.
- When adopting PostgreSQL, validate its migrations, constraints, and synchronization behavior against PostgreSQL before switching deployments.
- Gmail and LLM adapters using fakes or mocks.
- Credential handling without logging secrets.
- Transactional persistence of classifications, links, and events.

### Frontend tests

- Application list/detail and history.
- Review and manual correction flows.
- Loading, empty, and error states.
- Date/company/status filters.
- Sankey input and rendering for empty and populated funnel data.

### End-to-end tests

Keep end-to-end coverage focused on critical flows: connect an isolated test identity or mock provider, sync messages, review an uncertain result, verify application status/history, and validate analytics. Never use tests that send, delete, or modify real user email.
