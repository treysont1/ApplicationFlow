# ApplicationFlow Architecture

## Purpose and scope

ApplicationFlow is a personal internship application tracker. It reads recruiting-related email from one Gmail identity, classifies messages, groups them into applications, preserves application history, and visualizes recruiting outcomes.

This document describes the approved MVP direction. It does not specify deployment infrastructure or provider-specific implementation details that have not yet been decided.

## Technology stack

- Frontend: React and TypeScript
- Backend: Python and Flask
- Database: PostgreSQL
- ORM and migrations: SQLAlchemy; use a migration tool compatible with the project when implementation begins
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
 PostgreSQL via SQLAlchemy
```

The backend is responsible for OAuth interactions, Gmail synchronization, classification validation, application grouping, event history, and analytics aggregation. The frontend presents applications, review actions, history, and analytics.

Keep API handlers focused on request validation, authorization, service invocation, and response formatting. Put workflow and domain rules in services rather than route handlers. Keep Gmail and LLM integrations behind adapters so business logic and tests do not depend on external providers.

No queue, distributed service, webhook subscription, or real-time synchronization is required for the MVP. Gmail synchronization is manual. Revisit background processing only if measured sync duration or reliability makes synchronous/manual processing unsuitable.

## Main workflows

### Gmail connection and synchronization

1. Connect one Gmail identity using Google OAuth with read-only access.
2. Fetch messages using a six-month default lookback.
3. Allow the user to choose a lookback up to 24 months; require confirmation for a period longer than the default.
4. Store only the Gmail message ID and received timestamp needed for deduplication and processing. Do not retain email body content.
5. Retrieve message content transiently when needed for classification.
6. Report synchronization failures explicitly and allow a safe retry. Persist synchronization progress after each page; a later manual request may recover a run only after more than 60 minutes without progress. A run generation fences writes from any superseded worker.

Repeated or overlapping synchronization must not create duplicate email records, classifications, application links, or events.

### Classification and review

The classifier extracts recruiting relevance, company, role, internship period, and a recruiting event. Validate all structured output before using it. The fixed overall confidence threshold is `0.80`. A recruiting-related result is auto-accepted only when company, role, internship period, and event are present and valid; an interview event also requires a positive round number. Missing or ambiguous values and below-threshold confidence route to human review. Non-recruiting results do not require application fields.

Preserve the latest validated AI result and any human correction separately on one classification record per email. The human correction is authoritative for display and subsequent processing; automated reprocessing must not overwrite it. Correction revision history is not part of the MVP.

The LLM provider is not selected. Keep a provider-neutral adapter boundary and use fake responses for development and tests until a provider is approved. Do not retrieve real Gmail message bodies for classification or send email text to an external provider until the provider, permitted payload, consent, and retention/training policy have been reviewed and explicitly approved.

### Application management

An application represents one company, role, and internship period. A company may have multiple applications. When role or period cannot be reliably distinguished, route the result for review instead of silently merging or splitting applications.

Model recruiting progress as an event history. The fixed lifecycle includes:

- Application received
- Under review
- Online assessment
- Interview round, with a round number
- Rejected
- Offer
- Withdrawn

Rejection and withdrawal are terminal events. A new position or internship period is a new application. “Ghosted” is deferred from the MVP and is not an event or status in the initial model.

Current application status should be derived from its valid event history rather than maintained as an independent source of truth. The exact ordering and correction rules for conflicting or out-of-order event timestamps still need to be specified.

“Incomplete” is supported, but whether it is a recruiting lifecycle status or a separate data-quality/review state remains unresolved. Prefer modeling it separately from recruiting outcomes if it means that evidence or required application details are missing.

### Analytics

The dashboard supports filters for application date range, company, and current status. It provides application-to-interview and interview-to-offer conversion metrics and a Sankey diagram.

Use unique applications for conversion counts. The agreed cohort interpretation is:

- Application-to-interview: eligible applications with at least one interview divided by eligible applications.
- Interview-to-offer: applications with an offer divided by applications with at least one interview.
- Incomplete applications are excluded from conversion calculations.

The event that defines the date cohort, and whether separate offer/rejection outcome rates will be shown, still require a product decision. Do not imply that date filters or unconfirmed outcome-rate definitions are settled.

## Privacy and security boundaries

- Request Gmail read-only permissions only. Never send, delete, or modify a user's email.
- Do not persist email body content. Keep any fetched content transient and minimize what is sent to classification.
- Store OAuth credentials securely; do not log tokens, secrets, or email body content.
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

1. LLM provider, allowable email fields, consent, and retention/training settings.
2. Whether “incomplete” is a recruiting status or a data-quality/review state.
3. Date cohort semantics and definitions for any additional offer/rejection rates.
4. Handling of missing role/period and manual merge/split behavior.
5. Event correction, supersession, and out-of-order timestamp rules.
