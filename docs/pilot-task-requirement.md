# Pilot Ticket 1 — Create a task (clarified)

Owner decisions accepted: 2026-12-02.

This is the revised requirement for the next live dashboard run. It supersedes the unanswered questions in the previous planning run and supplements the original draft in the pilot repository. The previous runs remain unchanged. This document does not authorize automatic plan approval or merge.

## Business requirement

Add `POST /tasks` to the task-tracker pilot with a validated title and a bounded, single-process in-memory task store. No authentication, database, or deployment changes.

## Acceptance criteria

1. Accept JSON containing exactly one string field, `title`. Trim leading/trailing whitespace, preserve internal whitespace, and require 1–120 Unicode code points after trimming.
2. Return HTTP 201 with a unique UUID `id`, normalized `title`, and `status: "todo"`. Duplicate titles are allowed; each valid request creates a distinct task and ID.
3. Reject missing, null, non-string, blank, over-limit titles and unknown fields with HTTP 422. Invalid input must not create tasks. Validate input before checking storage capacity, so invalid input retains its 422 behavior even when full.
4. No `Location` header is required. JSON object field ordering is not part of the response contract; assertions should compare parsed fields.
5. Use single-process in-memory storage with independent state per test. Restarting the application loses all tasks; document this explicitly.
6. Store at most **1,000 tasks per application instance**. A valid request when 1,000 tasks already exist returns **HTTP 503** without creating or replacing any task. The 1,000th valid creation succeeds; the next is rejected. Concurrent requests must not exceed the limit. Use existing FastAPI error conventions; no additional header contract is required.
7. Preserve existing health tests unchanged. Add success, invalid-input, 1/120/121-code-point boundaries, whitespace, Unicode, duplicate-title/distinct-ID, storage-isolation, capacity-boundary, and no-mutation-on-rejection tests. Verify the capacity guarantee under concurrent requests where applicable to the chosen implementation.
8. Document the endpoint, successful response, validation errors, and capacity error in OpenAPI. Add a README request example and explain the in-memory storage and 1,000-task limit.

## Scope exclusions

No listing, retrieval endpoint, deletion, completion, persistence, new dependencies, CI changes, or deployment changes. After reaching capacity, this pilot has no task-deletion operation; restarting clears the store. A future persistence/lifecycle ticket can change that behavior.

## Next action

Start a new live run with these details. Review the resulting plan before approving implementation. The dashboard's **Live pilot run** defaults contain this clarified requirement. The repository's source baseline is unchanged so the pinned onboarding tree remains valid.
