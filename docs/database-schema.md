# ApplicationFlow Database Schema

## Scope

This describes the SQLAlchemy relational model and its integrity rules. The
single-user MVP uses SQLite; PostgreSQL may be adopted later if product
expansion or write concurrency warrants it. The schema preserves the stated
privacy, history, ownership, and idempotency requirements.

Do not store email body content. Retain Gmail message ID and received timestamp for deduplication and processing provenance.

## Entities

### `users`

Represents the personal account.

Suggested attributes:

- `id`
- `google_subject` (unique, stable OIDC subject)
- `verified_email`
- `created_at`
- `updated_at`

Relationship: one user has one connected Gmail identity in the MVP.

### `oauth_accounts`

Represents the user's Google authorization.

Suggested attributes:

- `id`
- `user_id` → `users.id` (unique)
- unique `(id, user_id)` key for composite ownership references
- `gmail_email`
- `granted_scopes`
- encrypted access and refresh token bytes
- access-token expiry
- connection status (`connected` or `reauthorization_required`)
- `last_successful_sync_at`
- `created_at`, `updated_at`

Constraints:

- Enforce one active Google identity per user for the MVP.
- Use the dedicated environment-supplied Fernet key to encrypt token values before persistence.
- Never store credentials in plaintext or logs; public account representations omit token columns.

Production key storage and rotation remain open security decisions.

### `emails`

Represents the minimal Gmail metadata retained after retrieval.

Suggested attributes:

- `id`
- `oauth_account_id` → `oauth_accounts.id`
- `user_id` → `oauth_accounts.user_id` (denormalized owner key)
- `gmail_message_id`
- `received_at`
- `created_at`

Constraints:

- Unique `(oauth_account_id, gmail_message_id)` for idempotent synchronization.
- Backfill `user_id` from the owning OAuth account; enforce the pair with a
  composite foreign key to `(oauth_accounts.id, oauth_accounts.user_id)`.
- Expose unique `(id, user_id)` for application-link and event ownership
  references. SQLite connections must enable foreign-key enforcement.
- Do not add body, attachment, or full raw-message columns.

The Gmail message ID and received timestamp are retained as agreed. Other message metadata should not be persisted unless a concrete product need is approved.

### `sync_runs`

Stores only the latest synchronization summary for each OAuth account; a new run overwrites its previous summary.

Suggested attributes:

- `oauth_account_id` → `oauth_accounts.id` (primary key)
- requested UTC start and end timestamps
- status (`running`, `completed`, `partial`, `failed`, or `cancelled`)
- phase (`metadata`, `classification`, or `completed`)
- requested UTC start and end, latest progress, and finish timestamps
- metadata and classification coverage-through timestamps
- current date-window start and end timestamps
- whether cancellation was requested
- internal run generation used to reject writes from a superseded worker
- aggregate page, found, inserted, duplicate, skipped, and failed counts
- aggregate Gmail request, local prefilter, classifier, and retry timings and counts
- sanitized error categories only

Each phase scans consecutive seven-day windows. A coverage-through timestamp advances only after a window's Gmail pagination completes, so it represents calendar-range coverage rather than an estimate based on page or message counts. Cancellation is cooperative: already committed pages and classifications are preserved, and the worker records a terminal `cancelled` status at its next safe checkpoint.

`performance_metrics` contains cumulative, privacy-safe integer counters and
durations for Gmail list/metadata/content attempts, reuse of stored timestamps,
candidate prefilter checks, matches and duration, classifier calls, and Gmail
failures/retry backoff. For classifiers that report phase measurements, it also
contains aggregate logical, processed, and cached prompt-token counts, cache
setup and derived prompt-prefill/generation durations, output-token counts, and
maximum reported model memory. It contains no message IDs, queries, provider
payloads, or email content.

The progress timestamp supports recovery from a process interruption: a later manual sync may replace a `running` summary only when its latest progress is more than 60 minutes old. Existing summaries are backfilled from their start timestamp when this field is added.

Do not persist failed message IDs, Gmail page tokens, raw errors, provider payloads, or email content.

### `companies`

Represents a normalized, user-scoped company identity.

Suggested attributes:

- `id`
- `user_id` → `users.id`
- `name` (maximum 255 characters)
- `normalized_name`
- `created_at`

Unique `(user_id, normalized_name)`. A company can be associated with many applications owned by the same user.

### `applications`

Represents one application for one company, role, and internship period.

Suggested attributes:

- `id`
- `user_id` → `users.id`
- `company_id` → `companies.id`
- `role` and `role_normalized` (maximum 255 characters)
- `internship_period` and `internship_period_normalized` (maximum 120 characters)
- `created_at`, `updated_at`

The application identity is company + role + internship period. Complete normalized identities have a per-user uniqueness constraint. Role and period may be null for an explicitly confirmed incomplete application. Each such confirmation starts as a separate application; company-only matches do not automatically group. Fuzzy identity comparisons produce suggestions only. A user can manually merge applications or split selected email links.

`is_incomplete` is derived from a missing role or period; it is not a persisted recruiting status. Current recruiting status is derived from application events.

### `application_events`

Represents a recruiting event in an application's history.

Suggested attributes:

- `id`
- `application_id` → `applications.id`
- `user_id` for ownership enforcement
- event type
- interview round number, nullable and applicable only to interview events
- event occurrence timestamp
- action (`record` or `retract`)
- origin (`classification` or `manual`)
- optional source `email_id` and `classification_id`
- optional `supersedes_event_id`
- `created_at`

Initial event types:

- `application_received`
- `under_review`
- `online_assessment`
- `interview`
- `rejected`
- `offer`
- `withdrawn`

“Ghosted” is deferred and is not an event type. Rejection, offer, and withdrawal are terminal events and may occur at any point in the progression, including when intermediate events are absent. No later recruiting event is valid for that application; a later internship period or position is represented by a new application. Current status is derived from valid event history, not stored as a second authoritative value.

The expected order for recorded nonterminal events is application received, under review, online assessment, then interview rounds in ascending order. If timestamps conflict with this progression, flag the history for human correction rather than silently changing dates or reordering events. Current status is derived from the most advanced active event; conflicting terminal outcomes have no canonical status. Database checks enforce the event type/action shape and require a positive round for interviews.

Corrections and retractions append event rows that reference the row they supersede. Superseded rows remain in history but do not affect current status. Initial event time comes from the source email's Gmail received timestamp.

A composite self-referencing foreign key requires a superseded event to belong
to the same application and user as its replacement or retraction.

When merging, source events are reassigned to the target application and the
source application record is removed. A merge requires explicit user
confirmation because it is not undoable. When splitting a shared email, the
new application receives copies of its active event snapshot; the source keeps
the full correction/retraction chain. The copied records start a new history
chain for the new application.

### `email_classifications`

Stores the latest validated classification and current human decision for an email. There is at most one row per email.

Suggested attributes:

- `id`
- `email_id` → `emails.id` (unique)
- `ai_result` (latest validated structured output, including confidence; nullable when no valid result has been produced)
- `human_correction` (validated structured correction, nullable)
- review status (`accepted`, `review_required`, or `corrected`)
- sanitized review reason codes
- `created_at`, `updated_at`

The fixed confidence cutoff is `0.80`. It contributes to review reasons, along with missing or inconsistent fields. Interview events require a positive round number; non-interview events must not have one. All model results currently require human review, regardless of confidence or recruiting relevance. Human corrections do not include a confidence score.

Keep the latest AI result and human correction in separate fields. The correction is authoritative for display and subsequent processing and must survive reprocessing. The MVP does not keep correction revision history. Store only normalized validated output and safe reason codes; never store email bodies or raw provider responses.

Database constraints require an AI result for `accepted` records and a human correction for `corrected` records. `review_required` records must not already have a human correction.

### `application_email_links`

An email normally links to one application. This link table supports explicitly multi-application messages and manual split/merge operations.

Suggested attributes:

- `application_id` → `applications.id`
- `email_id` → `emails.id`
- `user_id` for application ownership enforcement
- `link_origin` (`classification` or `manual`)

Unique `(application_id, email_id)`. Composite foreign keys require the link's
`user_id` to match both its application and email, preventing cross-owner
associations at the database layer. Multiple applications can link to one email
only through an explicit workflow. A move split deletes its source application
when no email links or events remain.

### Application-event ownership

`application_events` carries the same `user_id` ownership key. Composite
foreign keys require it to match both the owning application and any source
email, so an event cannot associate a user's application with another user's
email.

The application list API publishes the canonical event-type list used by the
backend. The frontend validates that contract before allowing event history
management, so event values must stay aligned across the database, API, and UI.

## Relationship summary

```text
users 1 --- 1 oauth_accounts
users 1 --- many applications
oauth_accounts 1 --- many emails
oauth_accounts 1 --- 0..1 latest sync_run
companies 1 --- many applications
applications 1 --- many application_events
emails 1 --- 0..1 email_classifications
emails many --- many applications (normally one application per email; multiple only when explicitly described)
```

## Integrity and idempotency

- Enforce unique Gmail message IDs within their connected account.
- Use database transactions when storing a classification, linking it, and creating an event.
- Ensure repeated sync or classification does not create duplicate events.
- Enforce one classification record per email and preserve human corrections across reprocessing.
- Make manual corrections durable and authoritative across reprocessing.
- Use foreign keys and suitable deletion behavior; avoid deleting application history as an accidental side effect of disconnecting Gmail.
- Keep current status derived from event history until a measured performance need justifies a cache.
- SQLite serializes writes and does not implement row-level `SELECT ... FOR UPDATE` locking. Keep the MVP deployment to one application instance, and verify overlapping synchronization and stale-run recovery against SQLite. Revisit PostgreSQL if concurrency needs exceed these constraints.

## Analytics semantics

The cohort date is the timestamp of an active `application_received` event. If there is no active event of that type, use the earliest active recorded event timestamp. Active events are record actions not superseded by a later record or retraction. If an application has no active recorded events, exclude it from date-filtered results. Date ranges are inclusive in the user's local timezone, with boundaries converted to UTC for timestamp comparisons. Company and current-status filters combine with the date filter. Without a date filter, users can independently include eventless applications in Sankey flows and metric denominators; both options default to off. Eventless applications have no current status and do not match a current-status filter.

Use unique applications as the counting unit. Incomplete applications are excluded from conversion and outcome-rate denominators, but remain eligible for Sankey flows. The agreed metrics are:

- Application-to-interview: complete cohort applications with at least one active interview event divided by all complete cohort applications.
- Interview-to-offer: complete cohort applications whose current status is offer divided by complete cohort applications with an active interview event.
- Application-to-offer and application-to-rejection: complete cohort applications whose current status is offer or rejected, respectively, divided by all complete cohort applications.

The Sankey follows observed active-event progression. Missing stages are not inferred; connect consecutive observed stages directly. Numbered interviews are distinct stages. Terminal outcomes branch from the last observed stage, while ongoing applications end at their latest active stage. Route conflicting event chronology or terminal histories to a “Needs review” bucket. When included by the user, eventless applications are represented as an application received with no subsequent progress and explained as applications submitted that went nowhere; this is a visualization convention, not a recorded event. “Ghosted”, “Accepted”, “Declined”, and “No Answer” are not MVP event types and are not inferred.
