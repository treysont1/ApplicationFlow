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
- Configure PostgreSQL and SQLAlchemy.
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

- Define the extraction schema for recruiting relevance, company, role, internship period, and event.
- Implement a provider adapter for structured extraction; do not select or enable an external provider until its privacy and data-handling terms are approved.
- Validate output shape and values before use.
- Apply the fixed `0.80` confidence threshold. Auto-accept recruiting results only when company, role, internship period, and event are present and valid; interview events also require a positive round number. Route missing, ambiguous, inconsistent, or below-threshold results to review.
- Preserve AI output and human correction, with correction authoritative.
- Provide a review workflow for uncertain or incomplete results.

**Exit condition:** malformed, low-confidence, or under-specified results cannot silently become canonical application data.

## Phase 4: Application grouping and event history

- Group by company + role + internship period.
- Route ambiguous or missing identity information for human review.
- Persist recruiting event history with numbered interview rounds.
- Derive current application status from valid event history.
- Treat rejection and withdrawal as terminal; represent a new position or internship period as a new application.
- Ensure reprocessing respects human corrections and does not duplicate events.
- Decide whether incomplete is a lifecycle status or a separate review/data-quality state before implementing status behavior.

**Exit condition:** applications show their event history and current status, including corrections, without duplicate records on reprocessing.

## Phase 5: Application experience

- Add application list and detail/history views.
- Add manual correction and review actions.
- Include loading, empty, and error states.
- Confirm that human decisions remain authoritative after later synchronization.

**Exit condition:** users can inspect and correct the application history produced by email processing.

## Phase 6: Analytics and Sankey visualization

- Implement filters for application date range, company, and current status.
- Calculate unique-application application-to-interview and interview-to-offer conversions.
- Exclude incomplete applications from conversion calculations.
- Build the Sankey representation from defined lifecycle events.
- Do not include “ghosted” in the MVP.
- Set the date-cohort definition and any separate offer/rejection rate denominators before implementing those calculations.

**Exit condition:** chart and displayed metrics agree with tested aggregation rules and selected filters.

## Phase 7: MVP hardening

- Test retries, overlapping sync windows, provider failures, and revoked credentials.
- Review privacy boundaries, secret handling, and access checks.
- Add useful non-sensitive operational logging.
- Verify database constraints and migration behavior.
- Add a small end-to-end test for connect → sync → review → application history → analytics.

Do not add account deletion, background queues, Gmail push notifications, real-time sync, or multi-user collaboration as MVP requirements. Revisit them only when product needs are established.

## Decisions to settle before affected phases

1. LLM provider, permitted payload fields, user consent, and provider retention/training policy.
2. Whether incomplete is a recruiting status or a review/data-quality state.
3. Date cohort semantics and definitions for any additional outcome rates.
4. Whether one email may link to more than one application.
5. Missing-role/period grouping, manual merge/split behavior, and correction history.
6. Event ordering and supersession behavior for conflicting or out-of-order timestamps.

## Testing strategy

### Backend unit tests

- Structured extraction validation, confidence, and required-field review decisions.
- Application identity/grouping, including missing or ambiguous fields.
- Event ordering, terminal event behavior, interview round handling, and current-status derivation.
- Human corrections followed by reprocessing.
- Idempotency for repeated and overlapping Gmail syncs.
- Analytics cohort membership, unique application counts, filters, and incomplete exclusion.

### Backend integration tests

- Flask endpoints and authorization boundaries.
- SQLAlchemy persistence, constraints, and migrations against PostgreSQL.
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
