# ApplicationFlow Architecture

## Purpose and scope

ApplicationFlow is a personal internship application tracker. It reads recruiting-related email from one Gmail identity, classifies messages, groups them into applications, preserves application history, and visualizes recruiting outcomes.

This document describes the approved MVP direction. It does not specify deployment infrastructure or provider-specific implementation details that have not yet been decided.

## Technology stack

- Frontend: React and TypeScript
- Backend: Python and Flask
- Database: SQLite for the single-user MVP; PostgreSQL is a future option if
  expansion creates a need for greater concurrency or multi-instance deployment
- ORM and migrations: SQLAlchemy and Alembic
- Email: Gmail API with read-only OAuth access
- Classification: LLM structured extraction behind an integration boundary
- Visualization: Chart.js with Sankey visualization support

Do not add infrastructure or dependencies without a demonstrated requirement.

## System shape

Use a modular monolith:

```text
React + TypeScript
        |
   HTTP / JSON
        |
    Flask API
        |
Application and domain services
   |             |              |
 Gmail adapter  LLM adapter  Analytics
        |
 SQLite via SQLAlchemy
```

The backend is responsible for OAuth interactions, Gmail synchronization, classification validation, application grouping, event history, and analytics aggregation. The frontend presents applications, review actions, history, and analytics.

Keep API handlers focused on request validation, authorization, service invocation, and response formatting. Put workflow and domain rules in services rather than route handlers. Keep Gmail and LLM integrations behind adapters so business logic and tests do not depend on external providers.

No queue, distributed service, webhook subscription, or real-time synchronization is required for the MVP. Gmail synchronization is manual. Revisit background processing only if measured sync duration or reliability makes synchronous/manual processing unsuitable.

### Database choice

Use SQLite for the single-user MVP. The application enables SQLite foreign-key
enforcement on every application database connection, and the schema migrations
support SQLite. Keep the initial deployment to one application instance and
serialize write-heavy work such as synchronization. SQLite permits only one
writer at a time, and SQLAlchemy's `with_for_update()` does not provide
row-level locking with SQLite; test overlapping synchronization and recovery
behavior rather than assuming PostgreSQL locking semantics.

Revisit PostgreSQL if the product expands to multiple users or application
instances, or if measured write contention exceeds what SQLite can handle. A
database change requires a deliberate data migration and validation of schema,
constraints, and synchronization behavior; it is not just a connection-string
change.

## Main workflows

### Gmail connection and synchronization

1. Connect one Gmail identity using Google OAuth with read-only access.
2. Fetch messages using a six-month default lookback.
3. Allow the user to choose a lookback up to 24 months; require confirmation for a period longer than the default.
4. Scan the requested range in consecutive seven-day windows. Store the Gmail message ID and received timestamp for every message in each completed window. Report metadata and classification date coverage separately; only advance a coverage date after the window's Gmail pagination finishes.
5. Run a separate high-recall Gmail keyword query over the same date windows. Retrieve full content only for unclassified matches, parse text transiently, and skip attachment content. Fetch content again only on demand when a user opens a review preview.
6. Classify candidates locally during manual sync. Do not persist message bodies; all model results currently require human review. The recruiting-keyword filter bounds which messages reach classification, so the review queue is not a guarantee that every message in the lookback was classified.
7. Allow cancellation through an authenticated API request. Cancellation is cooperative at safe checkpoints, preserves completed metadata and classifications, and records a terminal `cancelled` state.
8. Report synchronization failures explicitly and allow a safe retry. Persist progress after metadata pages, date windows, and classification writes; a later manual request may recover a run only after more than 60 minutes without progress. A run generation fences writes from any superseded worker. Expose aggregate, privacy-safe timings and counters for Gmail calls, stored metadata reuse, prefilter results, classifier inference, and retry backoff; do not retain message IDs or content in these metrics.

Repeated or overlapping synchronization must not create duplicate email records, classifications, application links, or events.

### Classification and review

The initial local classifier uses MLX-LM with `mlx-community/Qwen3-8B-4bit` at a pinned revision. It extracts recruiting relevance, company, role, internship period, and recruiting event associations. An email normally maps to one application; allow multiple application associations only when the email explicitly describes multiple positions or internship periods. Ambiguous associations route to human review. Validate all structured output before using it. The fixed overall confidence threshold remains `0.80`, and company, role, internship period, and event are required for a complete recruiting result; an interview event also requires a positive round number. Missing or ambiguous values and below-threshold confidence route to human review. In particular, multiple distinct season/year references in a recruiting message add a `conflicting_internship_periods` review reason even when the model selects one with high confidence; preserve the model result for transparency and do not record its application event until a human confirms it. In addition, every model result currently requires human review, including complete high-confidence and non-recruiting results. Automatic acceptance is disabled pending a new untouched evaluation and a later product decision.

Preserve the latest validated AI result and any human correction separately on one classification record per email. The review queue can fetch a plain-text message preview on demand from Gmail using the stored message ID; return it without caching and never persist or log the body. Keep review actions unavailable until the preview loads, unless the user explicitly chooses to proceed without it. The human can confirm the extraction, edit recruiting fields, or mark the message as non-recruiting. The human correction is authoritative for display and subsequent processing; automated reprocessing must not overwrite it. Correction revision history is not part of the MVP.

Keep classification behind the provider-neutral adapter boundary. The selected MLX runtime processes message text on the local Apple Silicon machine; model weights are downloaded separately from Hugging Face, but Gmail content is not sent to that service. Do not send email text to a hosted provider unless the provider, permitted payload, consent, and retention/training policy have been reviewed and explicitly approved.

### Application management

An application represents one company, role, and internship period. Companies and applications are scoped to the user. Complete identities are normalized and exact matches are grouped automatically. If role or period is missing, create a separate provisional application for each explicitly confirmed source email; do not group incomplete applications based on company alone. Company and role values are limited to 255 characters, and internship periods to 120, before persistence. The user can manually merge applications or split/link selected messages. A merge explicitly removes the source application identity after moving its email links and events, and requires confirmation because it cannot be undone. When a move split leaves the source with no linked emails or events, delete the empty source application. When an email is shared during a split, the new application starts with a snapshot of active events; the source retains the complete supersession history. Fuzzy matches use the average similarity of normalized company, role, and period values, with a threshold of `0.85`; they are suggestions only and never merge automatically.

Persist the email owner alongside minimal message metadata and enforce composite database foreign keys for email-to-application and event-to-email ownership. This keeps cross-user associations invalid even if a service path omits an ownership check. For SQLite, enable foreign-key enforcement on every application database connection.

An email is associated with one application by default. The user can explicitly link it to multiple applications when it describes multiple positions or internship periods. Reprocessing a confirmed classification must not add duplicate links or events.

Model recruiting progress as an event history. The expected order for recorded nonterminal events is:

- Application received
- Under review
- Online assessment
- Interview round, with a round number

Interview rounds progress in ascending order. Rejection, offer, and withdrawal may occur at any point, including when intermediate events are absent, and are terminal events. No later recruiting event is valid for that application after a terminal event. A new position or internship period is a new application. “Ghosted” is deferred from the MVP and is not an event or status in the initial model. Events initially use the Gmail received timestamp.

Current application status is derived from active events rather than maintained as an independent source of truth. Show the most advanced status while flagging event-order or post-terminal chronology conflicts; conflicting terminal outcomes have no canonical status. Do not silently reorder events or change timestamps. Event corrections and retractions append rows that supersede earlier rows, preserving the audit history. Merging applications that leaves multiple active events from one source email is flagged for review. Keep “incomplete” as a review/data-quality state, separate from recruiting lifecycle status.

The application-list API publishes the canonical event type values, and the frontend validates this contract before rendering event edits. Keep the allowed values aligned with domain validation and database checks.

### Analytics

The authenticated `GET /api/analytics` endpoint accepts inclusive application-date ranges in the user's local timezone, company, and current-status filters. Date filters require an IANA `timezone`; without date filters it defaults to UTC. Convert local date boundaries to UTC for querying event timestamps. An application's cohort date is the time of its active `application_received` event; if none exists, use the earliest active recorded event. If no active recorded event exists, omit that application from date-filtered results. Without a date filter, users can independently include eventless applications in the Sankey and in metric denominators; both options default to off. Eventless applications have no current status and do not match a current-status filter.

Use unique applications for all counts. Conversion and outcome rates exclude incomplete applications, while the Sankey includes them. The agreed metrics are:

- Application-to-interview: complete cohort applications with at least one active interview event divided by all complete cohort applications.
- Interview-to-offer: complete cohort applications whose current status is offer divided by complete cohort applications with an active interview event.
- Application-to-offer and application-to-rejection: complete cohort applications whose current status is offer or rejected, respectively, divided by all complete cohort applications.

The Sankey starts with an “Applications” root and follows each application's observed active-event progression. For display only, omit `application_received` and `under_review` as routine stages; retain both as valid event/status types in history, APIs, and filters. Connect the remaining consecutive observed stages directly and do not infer other skipped stages. Interview rounds remain distinct and are labeled `R1`, `R2`, and so on. Show the unique application count below each node label and size flows according to the number of applications following each transition. Give each stage a distinct color, with each outgoing flow using its source stage's solid color. Terminal events branch from the last observed stage, and ongoing applications end at their latest displayed stage. Route conflicting chronology or terminal histories to a “Needs review” bucket rather than inventing an order. When eventless applications are included, represent them in the chart under “No Response,” indicating an application received without a later response; this is a visualization convention, not a recorded event or status. Do not add “Ghosted”, “Accepted”, “Declined”, or “No Answer” as statuses; these are not represented in the MVP event model.

## Privacy and security boundaries

- Request Gmail read-only permissions only. Never send, delete, or modify a user's email.
- Do not persist email body content. Keep any fetched content transient and minimize what is sent to classification.
- Store OAuth credentials securely; do not log tokens, secrets, or email body content.
- Flask session cookies are `HttpOnly` and `SameSite=Lax`; set
  `SESSION_COOKIE_SECURE=true` for HTTPS deployments. The local HTTP
  development default is false.
- Validate OAuth state and scope, and handle token expiration or revocation explicitly.
- Keep secrets out of source control and provide configuration through the project's runtime environment.
- Authorize every user-owned resource, even though the MVP is personal-only.
- Validate and constrain LLM output before persistence or display; treat provider output as untrusted input.

The precise token encryption/key-management mechanism and the LLM data-processing policy are not selected in this architecture document.

## Proposed backend boundaries

- `api/`: Flask routes and HTTP validation/serialization
- `services/`: synchronization, classification, review, application workflow, and analytics use cases
- `models/`: SQLAlchemy persistence models
- `integrations/gmail/`: OAuth and read-only Gmail API adapter
- `integrations/llm/`: extraction provider interface and implementation
- `analytics/`: funnel aggregation and Sankey data shaping
- `jobs/`: optional later home for work that must run outside a request; not a required MVP subsystem

The frontend should organize screens and state by feature (authentication, applications, review, and analytics), reusing shared UI components only where helpful.

## Decisions to revisit

Before implementing the affected behavior, settle:

1. Whether to enable automatic acceptance after a new untouched evaluation of the local classifier.
