# ApplicationFlow Database Schema

## Scope

This is a proposed initial relational model for the approved MVP, not a migration or a commitment to every optional field. It uses PostgreSQL through SQLAlchemy. Names and constraints may be adjusted to match the implementation conventions, while preserving the stated privacy, history, and idempotency requirements.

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
- `gmail_message_id`
- `received_at`
- `created_at`

Constraints:

- Unique `(oauth_account_id, gmail_message_id)` for idempotent synchronization.
- Do not add body, attachment, or full raw-message columns.

The Gmail message ID and received timestamp are retained as agreed. Other message metadata should not be persisted unless a concrete product need is approved.

### `sync_runs`

Stores only the latest synchronization summary for each OAuth account; a new run overwrites its previous summary.

Suggested attributes:

- `oauth_account_id` → `oauth_accounts.id` (primary key)
- requested UTC start and end timestamps
- status (`running`, `completed`, `partial`, or `failed`)
- start, latest page-progress, and finish timestamps
- internal run generation used to reject writes from a superseded worker
- aggregate page, found, inserted, duplicate, skipped, and failed counts
- sanitized error categories only

The progress timestamp supports recovery from a process interruption: a later manual sync may replace a `running` summary only when its latest progress is more than 60 minutes old. Existing summaries are backfilled from their start timestamp when this field is added.

Do not persist failed message IDs, Gmail page tokens, raw errors, provider payloads, or email content.

### `companies`

Represents a normalized company identity.

Suggested attributes:

- `id`
- `name`
- optional normalized lookup value
- `created_at`, `updated_at`

Relationship: one company can be associated with many applications.

### `applications`

Represents one application for one company, role, and internship period.

Suggested attributes:

- `id`
- `user_id` → `users.id`
- `company_id` → `companies.id`
- role/title
- internship period, if known
- review/data-quality state, including whether the application is incomplete
- `created_at`, `updated_at`

The application identity is company + role + internship period. Add a uniqueness rule only when normalization and missing-value behavior are defined; an overly strict constraint could prevent legitimate repeat internships or ambiguous cases. Cases that cannot be reliably grouped should go to human review.

“Incomplete” is a review/data-quality state, not a recruiting lifecycle status. Keep it separate from the status derived from application events.

### `application_events`

Represents a recruiting event in an application's history.

Suggested attributes:

- `id`
- `application_id` → `applications.id`
- optional `email_id` → `emails.id`
- event type
- interview round number, nullable and applicable only to interview events
- event occurrence timestamp
- origin (`automatic` or `manual`)
- confidence for automatically extracted events
- optional reference to the event or classification being superseded
- `created_at`, `updated_at`

Initial event types:

- `application_received`
- `under_review`
- `online_assessment`
- `interview`
- `rejected`
- `offer`
- `withdrawn`

“Ghosted” is deferred and is not an event type. Rejection, offer, and withdrawal are terminal events and may occur at any point in the progression, including when intermediate events are absent. No later recruiting event is valid for that application; a later internship period or position is represented by a new application. Current status is derived from valid event history, not stored as a second authoritative value.

The expected order for recorded nonterminal events is application received, under review, online assessment, then interview rounds in ascending order. If timestamps conflict with this progression, flag the history for human correction rather than silently changing dates or reordering events. The exact database constraint for interview round and event supersession rules remain to be defined alongside service behavior.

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

The fixed confidence cutoff is `0.80`. A recruiting-related result is auto-accepted only when company, role, internship period, and event are present and valid. An interview event also requires a positive round number; non-interview events must not have one. Results below the confidence cutoff, missing required fields, or otherwise inconsistent are routed to review. Non-recruiting results do not require application fields. Human corrections do not include a confidence score.

Keep the latest AI result and human correction in separate fields. The correction is authoritative for display and subsequent processing and must survive reprocessing. The MVP does not keep correction revision history. Store only normalized validated output and safe reason codes; never store email bodies or raw provider responses.

Database constraints require an AI result for `accepted` records and a human correction for `corrected` records. `review_required` records must not already have a human correction.

### `application_email_links`

An email normally links to one application. Use this link table to support the explicit exception where an email describes multiple applications, and to retain link provenance if needed.

Suggested attributes:

- `application_id` → `applications.id`
- `email_id` → `emails.id`
- link origin and confidence, if needed

Unique `(application_id, email_id)`.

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

## Analytics semantics

Conversion calculations use unique application counts, not email or event counts. Incomplete applications are excluded. The agreed metrics are:

- Application-to-interview: applications with at least one interview divided by eligible applications.
- Interview-to-offer: applications with an offer divided by applications with at least one interview.

The definition of the date cohort (for example, application creation versus first application-received event) remains open. Any separate offer/rejection rates need explicit denominators before implementation.

## Unresolved schema choices

- How to identify duplicates when company, role, or internship period is incomplete.
- What metadata is necessary beyond Gmail message ID and received timestamp.
- Event uniqueness, interview-round constraints, and supersession behavior.
