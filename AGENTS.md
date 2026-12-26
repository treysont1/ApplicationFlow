# ApplicationFlow Agent Instructions

## Project overview

ApplicationFlow is a personal internship application tracker. It reads recruiting email from one Gmail identity, classifies recruiting activity, groups messages into applications, maintains event history, and visualizes recruiting outcomes.

The MVP includes read-only Gmail access, manual synchronization, classification with human verification, application status/history, and a Sankey visualization. It does not require real-time synchronization, team collaboration, account deletion, or distributed background-processing infrastructure.

See:

- [Architecture](docs/architecture.md)
- [Database schema](docs/database-schema.md)
- [Development roadmap](docs/development-roadmap.md)
- [Product specification](README.md)

## Technology stack

- Frontend: React + TypeScript
- Backend: Python + Flask
- Database: SQLite for the single-user MVP; PostgreSQL is a future option if
  expansion requires greater concurrency or multi-instance deployment
- ORM: SQLAlchemy
- Email: Gmail API with read-only Google OAuth
- Classification: LLM structured extraction behind an integration boundary
- Charts: Chart.js / Sankey visualization

Do not introduce additional frameworks, services, or dependencies without a concrete need.

## Architectural conventions

- Keep the application a modular monolith unless a demonstrated need requires otherwise.
- Keep Flask routes thin: validate HTTP input, authorize, call a service, and format the response.
- Put application workflows and business rules in services, not route handlers or UI components.
- Keep Gmail and LLM integrations behind adapters so they can be tested independently.
- Keep domain logic independent of external provider response formats.
- Model applications by company + role + internship period; route ambiguous identity/grouping to human review.
- Represent recruiting progress as an event history and derive current status from valid events rather than maintaining competing sources of truth.
- Preserve AI extraction and human corrections separately. Human corrections are authoritative and must survive reprocessing.
- Keep Gmail message ID and received timestamp for deduplication; do not persist email body content.
- Make synchronization and classification idempotent.
- Keep the MVP database deployment to one application instance; SQLite serializes writes and does not provide row-level `with_for_update()` locks.
- “Ghosted” is deferred from the MVP. Rejection and withdrawal are terminal; a new position or internship period is a new application.
- Do not assume the LLM provider, incomplete-state semantics, date cohort definition, or any undecided schema rules. Consult the architecture documents and ask before making a decision that materially affects them.

## Coding standards

- Follow existing naming, formatting, typing, and error-handling patterns.
- Use Python type hints for new or modified Python code.
- Use precise frontend and API types; validate untrusted input at boundaries.
- Keep changes small and focused; do not implement unrelated roadmap work.
- Prefer explicit errors and actionable user-facing failure states. Do not silently swallow provider, parsing, or persistence errors.
- Avoid comments unless they clarify non-obvious behavior.
- Never hardcode API keys, OAuth credentials, encryption keys, or other secrets.
- Do not store email bodies, raw provider payloads, or sensitive data in logs.

## Testing requirements

- Add focused tests for new behavior and bug fixes.
- Use unit tests for domain rules including grouping, status derivation, validation, and analytics calculations.
- Test Gmail/LLM integrations through fakes or mocks; tests must not modify real user email.
- Test persistence constraints and migrations with SQLite for the MVP; test with PostgreSQL before adopting it as a future database.
- Verify idempotency, overlapping sync, malformed extraction output, low-confidence results, and human corrections across reprocessing.
- Test frontend success, loading, empty, and error states for changed flows.
- Run the smallest relevant test/lint/type-check commands after changes and report what was run.
- Documentation-only changes do not require tests unless documentation checks exist.

## Security requirements

- Request and use Gmail read-only scope only. Never send, delete, label, or modify user email.
- Validate OAuth state and granted scopes; handle expired and revoked tokens explicitly.
- Store credentials securely and never expose tokens to the browser, responses, logs, or source control.
- Treat all Gmail content and LLM output as untrusted input. Validate structured data before persistence or display.
- Do not send email content to an external LLM unless the provider, data sent, consent, and retention/training policy have been approved.
- Minimize transient email content used for classification and never persist the message body.
- Enforce ownership checks for user data even though the MVP is personal-only.
- Use safe database access patterns and validate user-controlled filters and identifiers.
- Do not claim security properties (such as a particular encryption or key-management scheme) without implementing and verifying them.

## Instructions for coding agents

1. Read the relevant source, tests, and documentation before editing. Check the current worktree and preserve unrelated user changes.
2. Confirm the requested scope. Do not implement the whole application when asked for a focused feature or documentation.
3. For complex or schema-affecting work, describe the approach and identify unresolved decisions before implementation; do not guess at decisions listed as open in the architecture documents.
4. Make the smallest coherent change that satisfies the request. Update directly related documentation and call sites.
5. Add or update focused tests for behavior changes. Never use production accounts or real user email in tests.
6. Run relevant checks, inspect the resulting diff, and report any checks that could not be run.
7. Do not add a dependency or infrastructure component unless it is necessary and justified.
8. Do not change Gmail permissions to include write access or retain email body content as a convenience.

## Git and Version Control Guidelines

- Never commit directly to `main`.
- Create a feature branch for each substantial feature or development milestone.
- Use descriptive branch names (e.g., feature/gmail-integration).
- Do not commit without explicit user approval.
- Before proposing commits, inspect all modified, deleted, and untracked files.
- Group logically related changes into separate commits.
- Use conventional commit messages (feat:, fix:, chore:, test:, docs:, refactor:).
- Never commit credentials, API keys, OAuth tokens, .env files, or other sensitive information.
- Before committing, review the staged diff.
- Ensure relevant tests pass before proposing a commit.
- Do not force-push or rewrite Git history without explicit approval.
- Explain the proposed commit breakdown before executing commits.