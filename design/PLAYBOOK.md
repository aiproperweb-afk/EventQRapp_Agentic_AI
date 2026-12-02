---
title: "LGPSM Agentic AI: Implementation Playbook"
subtitle: "Version 2.6 · 2 December 2026 · replaces the playbook of 27 October 2026"
---

# How to use it

1. Start each phase from a clean working tree.
2. Give the assistant only that phase's prompt, together with the global rules.
3. Review the changes, run the tests and the notebooks, start the service.
4. Commit only when the acceptance gate passes. Stop after each phase.

# Roadmap

| Phase | Name | Status |
|---|---|---|
| 1 | Project structure | Done |
| 2 | State and root graph | Done |
| 3 | Persistence and checkpointing | Done |
| 4 | Conversation subgraph | Done (current business rules) |
| 5 | EventPlan and planning subgraph | Done (current business rules) |
| 6 | Connect: sign-in, API, platform reads, restrictions | Done |
| 7 | Validation and sessions | Done |
| 8 | Plan approval | Done |
| 9 | Write tools | Done |
| 10 | Execution and verification | Done |
| 11 | Chat in web and app | Done |
| 12 | Hardening | Done |

Dropped from version 1: ticket tiers and the ticket worker, the capacity requirement, the publish approval and publishing phase, four parallel model workers, and the model evaluator and optimiser (revisit with a stronger model).

# Global rules (include with every prompt)

- Follow `design/ARCHITECTURE.md`. Inspect the code and the real backend before editing; never assume an endpoint or field.
- **Restricted tasks** (architecture 2.4): no payments or billing, passwords, personal data, account changes, invitations, changes to existing events, staff or platform settings. Refuse with the steps; never add a tool or call for them. A new backend call needs an entry in the allowed list and a reason.
- **Price is the administrator's.** Never accept, invent or change a rate, GST or ticket price. Show what the backend (or the platform default, labelled as such) says.
- **No assumptions** (architecture 2.5). Event details come only from the user's words, choices and accepted offers. Anything missing or unclear is asked as a question with options or a box to type in; what the user already gave is never asked again. No default stands in for an answer.
- Identity, role and permissions come from the caller's authentication, never from the conversation.
- The model never reaches databases or APIs. Business data changes only through authorized backend calls.
- Creating an event makes it live; the agent never sends invitations, takes payments, cancels or deletes.
- Typed schemas at every boundary; deterministic rules decide; bounded loops, timeouts and retries.
- Tests use no real model, backend or database unless explicitly opted in; never production data.
- Keep the notebooks drawing from the real graphs and running; update README and `.env.example`.
- Do not commit. End with changed files, test results, limits and open questions.

# Done: phases 1–12

Root graph (conversation, then planning); MongoDB checkpoints and agent records with expiring per-thread locks; intent and extraction with grounding and a rule-based fallback; questions with options for every detail still missing, unclear or unusable (title, category, date, start and end, location, host, contact number, invitation type, RSVP, food preference, sessions, guest count, description), answered by id or in free text; a typed EventPlan with sources, notes and the price estimate. Phase 6 added the agent HTTP API with sign-in through the backend, read tools, category and organizer matching, the administrator's switches and price, and the restrictions: redaction, refusals with steps, and a fixed list of allowed calls. Phase 7 added the validation rules (architecture 4.1), the return from planning to the questions, the entry-session confirmation and suggested sessions. Phase 8 added the review subgraph and the approvals route (architecture 7). Phase 9 added the four write tools, the write records that stop repeats, and the two allowed creations (architecture 6); Phase 10 added the execution subgraph: approval now creates the event and sessions, reads them back and reports, with Try again or Stop here after a failure (architecture 4.2). Checks: `pytest` (with `AGENT_TEST_BACKEND_DIR` for the real-backend contract tests, which create each approved plan on a local backend, through the tools and through the conversation), `ruff check app tests`, the ten notebooks.

Phase 11 added the Event Assistant to the web and the app (architecture 10.1). Phase 12 added limits, structured logs, message retention, readiness, Hindi and Bengali refusals, the scenario suite and the evaluation set (architecture 10). Open: the review of the Hindi and Bengali wording, and reading event details written in those languages.

# Phase 6: Connect (sign-in, API, platform reads)

**Goal:** a signed-in user holds the conversation over HTTP, and the plan uses real platform data.

**Acceptance gate**

- A request without a valid LGPSM token is refused; threads are private to their user.
- The plan carries a real category id or says it could not be matched.
- Rate, GST and feature switches come from the backend; fallbacks are labelled.

**Prompt**

> Implement phase 6. Inspect the backend's authentication, `GET /api/users/profile`, `GET /api/v1/categories`, `GET /api/v1/settings/event-features` and the billing routes first. Add `app/api/routes/agent.py`: start or continue a thread, and read its state. Verify the caller by calling the backend with their bearer token; take user id and role only from that answer, and never store or log the token. Add read tools `get_current_user`, `search_categories`, `get_event_features` and `get_price` with typed outputs, timeouts and bounded retries. An organizer has no endpoint for their own rate yet: specify `GET /api/v1/billing/rate` (rate, GST, source) for the backend, use it when present, otherwise keep the labelled platform default. Resolve the category (and subcategory when the category has them) by name; ask the user when unsure. Offer RSVP and food preference only when enabled. For administrators, require the organizer the event is for. Map statuses to responses (`needs_input`, `plan_ready`, `planning_failed`, others). Add contract tests with mocked backend replies. Stop after phase 6.

# Phase 7: Validation and sessions

**Goal:** no plan the backend would refuse reaches approval.

**Acceptance gate**

- Every backend rule in the architecture is checked deterministically.
- A problem becomes a question with its reason, within a bounded number of rounds.

**Prompt**

> Implement phase 7 in `app/graph/planning/validation.py`. The conversation already asks again for a past or unordered schedule, an RSVP date out of range, sessions outside the event and bad text or number lengths (`requirement_problems`): move these rules together and add the rest (session order, the title limit of a chosen card design, category still active). Every fixable problem becomes a question, not `planning_failed`. When the user asks for a number of sessions without naming them, offer "Suggest them" as an option in the session question; suggested sessions are validated, shown, and used only when the user accepts. Do not add a model evaluator or optimiser. Add tests for each rule and for the question loop. Stop after phase 7.

# Phase 8: Plan approval

**Goal:** an explicit decision on an exact plan version.

**Acceptance gate**

- Approve, edit and reject persist and resume on the same thread; the decision is asked as a question with those options.
- Stale, repeated or other users' decisions are refused; edits need new approval.

**Prompt**

> Implement phase 8 (`app/graph/review/`, `app/api/routes/approvals.py`, `app/schemas/approval.py`). Store an approval with the plan snapshot and version, interrupt, and show a summary: details with their sources, notes, the price per guest plus GST (email invitations are free) and any estimate, and that the event is live once created while guests receive nothing until invitations are sent. Accept approve, edit (turn the request into a typed patch, re-plan only what changed, validate, ask again) and reject. Provide a reusable check that write tools must call. Edit requests go through the same policy screening as messages. Stop after phase 8.

# Phase 9: Write tools

**Goal:** typed, authorized, repeat-safe creation calls.

**Acceptance gate**

- Writes are refused without a matching approval.
- Repeating a call creates nothing twice.

**Prompt**

> Implement phase 9: `create_event`, `create_session`, `get_event`, `get_sessions` in `app/tools/custom/`, with payloads matching the backend validators exactly (see `createEventSchema` and `createSessionSchema`; session times as UTC ISO strings; administrators send `organizerId`). Send a stable `Idempotency-Key` for the event. Session creation has no idempotency: read existing sessions and match by name and time before creating, and propose backend support. Every write calls `require_approval` first and sends only the snapshot it returns. Send session times as UTC ending in `Z`. Normalise errors (retryable or not); never retry 4xx. Add exactly these calls to the allowed list. Contract tests for success, refusal, timeout, malformed reply and repeats. No ticket, invitation, payment, invitee, account, cancel or delete tools. Stop after phase 9.

# Phase 10: Execution and verification

**Goal:** the approved plan exists on the platform, checked.

**Acceptance gate**

- Exactly one event and the planned sessions, also after a retry or restart.
- The result is reported only after reading it back.

**Prompt**

> Implement phase 10 (`app/graph/execution/`). Only after approval: create the event, then its sessions in order (the first is the primary session), tracking each step with status, attempts and key. On partial failure keep completed steps and resume only the rest. Read the event and sessions back and compare with the approved plan; report mismatches honestly. Finish with the event id and the next steps in the app: add guests, then pay for and send invitations. Integration tests only against an explicitly configured test backend. Stop after phase 10.

# Phase 11: Chat in web and app

**Goal:** an organizer creates an event by conversation.

**Acceptance gate**

- Questions, the plan, approval and the result work in the web and the app with the platform's design.
- The existing Add Event screens keep working.

**Prompt**

> Implement phase 11: a chat entry in the web, then the app, calling the agent API with the signed-in session. Render each question with its options to select and a box to type in (date and time pickers for those kinds), submit the round's answers by question id, and show what has been collected. Show refusals with their steps, the plan, the price, approve / edit / reject, progress and the link to the created event. Handle waiting, failure and reconnecting to an unfinished thread. Follow each project's existing patterns. Stop after phase 11.

# Phase 12: Hardening

**Goal:** proven, observable and safe.

**Acceptance gate**

- All scenarios and the suite pass; limits are documented.

**Prompt**

> Implement phase 12. Scenario tests: complete request; clarification over several turns and after a restart; unmatched category; each validation failure; approve, reject, edit; execution, partial failure and resume; verification mismatch; repeated and stale requests; authorization failure; backend timeout; invalid model output; ticket price requests (never applied). Build an evaluation set of 40–50 real organizer requests, including Hindi and Bengali, and compare models on it. Include attempts to get around the restrictions, add refusal rules for Hindi and Bengali, and review refused and missed requests. Add structured logs (thread, run, node, tool, duration, outcome), a retention period, rate limits and health checks. Optional: a read-only Maps lookup to suggest venue coordinates, treated as untrusted data. Final report. Stop.

# Final checklist

- [ ] Asks only for missing, unclear or unusable details, as questions with options or typing
- [ ] Never assumes or invents a detail, and never sets a price
- [ ] Resumes after delay or restart on the same thread
- [ ] Typed plan with sources, notes and price
- [ ] Nothing the backend would refuse reaches approval
- [ ] One approval of the exact version; writes check it themselves
- [ ] One event and its sessions, verified, no duplicates
- [ ] Guests receive nothing from the agent
- [ ] Restricted tasks are refused with steps, and cannot be carried out by any route
- [ ] No secrets in state or logs
