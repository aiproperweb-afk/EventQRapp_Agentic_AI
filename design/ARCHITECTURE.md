---
title: "Event Creation Agent: Architecture"
subtitle: "Version 2.0 · 26 November 2026 · replaces version 1.0"
---

# 1. What changed since version 1

Version 1 was written before much of the current product. These are the corrections, checked against the backend, web and app code.

| Topic | Version 1 | Now |
|---|---|---|
| Money | Ticket tiers with prices the plan proposes | No ticket prices. The **administrator** sets one price per invitation (default ₹3) and GST (default 18%) |
| Required details | Title, type, date, city, capacity | Title, type, date, location, **host name, 10-digit contact number**. No capacity |
| Publishing | Create a draft, approve again, publish | An event is **live when it is created**. There is no draft or publish step |
| Approvals | Two (plan, publish) | **One** (plan). Sending invitations stays a manual, paid step in the app |
| Sessions | Optional extras | Every event has at least one session (`Entry Session` by default) |
| Card | Template worker, media upload | Standard (master) card by default; invitation type Digital, Print or Both |
| Workers | Four parallel model workers, model evaluator and optimiser | Code does category matching, scheduling and validation; the model only suggests wording and, when asked, session names |
| Runtime | LangGraph.js inside Express | Separate Python service (FastAPI, LangGraph) that calls the backend's API |

# 2. Business rules the agent must follow

## 2.1 Accounts

- **Administrator**, **organizer** and **system user** (check-in staff). Only administrators and organizers create events.
- An organizer is an *individual* or an *organization*. An organization's name and logo appear on invitations; it may add an unverified GST number.
- An administrator creating an event chooses the organizer it belongs to.

## 2.2 Price (set only by the administrator)

- Each guest is billed **once**, when their invitation is sent or their printed card is downloaded.
- Price per guest = the organizer's own rate if the administrator set one, otherwise the platform rate. Platform default **₹3**; an organizer rate can be ₹0–20. A new platform rate applies to events created from then on.
- **GST 18%** by default, changeable by the administrator; it applies to bills made from then on.
- The organizer pays (Razorpay) **before** anything is sent or downloaded. An administrator sending on an organizer's behalf is not billed.
- Creating an event costs nothing.
- Bill = guests × rate, rounded to paise, plus GST rounded to paise. Example: 80 guests → ₹240.00 + ₹43.20 = ₹283.20.

The agent may **show** the price and an estimate. It never accepts a price from the user or the model.

## 2.3 An event

| Field | Rule | Agent behaviour |
|---|---|---|
| Title | Required, 3–50 characters (a card design may allow fewer) | Ask |
| Category (and subcategory where it has them) | Required; managed by the administrator | Ask for the type; match it to the catalogue |
| Location | Required for a physical event, up to 50 characters | Ask |
| Host name | Required, up to 100 characters | Ask |
| Contact number | Required, 10 digits | Ask |
| Start and end | Not in the past; end after start | Date from the user; 10:00–17:00 suggested; Asia/Kolkata |
| Description | Optional, up to 180 characters | Suggested, clearly marked |
| Invitation type | Digital (default), Print, or Both | Suggest Digital |
| Card | Standard card, or the organizer's own uploaded design (Digital only) | Standard card |
| RSVP | On by default with a last date; not for Print only; the administrator can switch the feature off | Suggest the day before the event |
| Food preference | Optional; not for Print only; can be switched off by the administrator | Off unless asked |
| Sessions | At least one, inside the event; the first is the primary session | `Entry Session` covering the event |

After invitations are sent or cards are made, an event can no longer be edited. Ended or cancelled events cannot change.

## 2.4 Not done by the agent

Uploading guest lists, sending or resending invitations, paying, downloading cards, assigning staff, check-in, cancelling and deleting stay in the web and app screens.

# 3. Architecture

| Layer | Responsibility | Must not |
|---|---|---|
| Model (Ollama today) | Read the user's words, suggest wording | Decide facts, prices, identity or permissions; call APIs or databases |
| Graph (LangGraph) | Order of steps, interrupts, retries | Hold secrets; invent data |
| Rules (Python) | Grounding, dates, validation, billing display | Be overridden by the model |
| Tools | Typed calls to the backend as the signed-in user | Bypass the backend; retry blindly |
| Backend (Express) | Business rules, authorization, data, price | Know about the model |
| Agent database | Checkpoints, threads, messages, runs, approvals | Hold the platform's business data |

Principles: the user's words are the only source of facts; every value shows whether it was confirmed or suggested; one human approval before anything is written; everything resumable; bounded loops and retries.

# 4. Workflow (target)

![Target workflow](target-workflow.png){width=3.1in}

1. **Conversation.** Load the thread, detect the intent, read the requirements, ask for what is missing. Other requests never start event creation.
2. **Planning.** Read the platform (categories, enabled features, the organizer's price), draft the plan with code, suggest session names only when a number was asked for without names, suggest a description, validate.
3. **Review.** Show the plan with sources, assumptions and the price. Approve, edit (re-plan the affected part) or reject.
4. **Execution.** Create the event once, create its sessions, read both back and compare, report the link and the next steps (add guests, send).

Built today: conversation and planning (drafting, description suggestion, validation by schema). The rest follows the playbook.

# 5. State, plan and status

State: thread and user ids, messages, requirements, missing fields with reasons, plan, planning error, errors, node trace, iteration, status; later approval, event id and execution steps.

**EventPlan (version 2):** title, description, category (resolved or unresolved), location, host (name, number), schedule with time zone, invitation type, RSVP, sessions, billing (rate, GST, source of the rate, expected guests, estimate), a source for every value, and assumptions to confirm.

| Status | Meaning |
|---|---|
| `needs_input` | Waiting for an answer |
| `plan_ready` | A valid plan is ready (approval follows in phase 8) |
| `planning_failed` | Structured error: code, message, fields, details |
| `general_query_handled`, `update_event_deferred`, `manage_sessions_deferred` | Not event creation |
| `max_iterations_reached` | Five rounds did not complete the requirements |

# 6. Backend calls (tools)

| Tool | Endpoint | Notes |
|---|---|---|
| `get_current_user` | `GET /api/users/profile` | Identity and role come from the caller's token |
| `search_categories` | `GET /api/v1/categories` | Match name; never invent an id |
| `get_event_features` | `GET /api/v1/settings/event-features` | Switched-off features are not offered |
| `get_price` | **Missing for organizers** | Needed: the organizer's own rate and GST before an event exists. Administrators have `GET /api/users/:id/rate` and `GET /api/v1/settings/pricing`; organizers only see GST in `GET /api/v1/billing/events` |
| `quote_invitations` | `POST /api/v1/billing/quote` | Only after guests are added |
| `create_event` | `POST /api/v1/events` | Send `Idempotency-Key`; administrators add `organizerId`. The reply says `published` |
| `get_event` | `GET /api/v1/events/:id` | Verification |
| `create_session` | `POST /api/v1/events/:eventId/sessions` | No idempotency yet: check existing sessions first. Times as UTC ISO strings |
| `get_sessions` | `GET /api/v1/events/:eventId/sessions` | Verification |

Tools run with the signed-in user's token, validate input and output, use timeouts, retry only transient failures (never 4xx), and refuse writes without a matching approval.

# 7. Human approval

One approval, of an exact plan version, stored with its snapshot. The summary states: *the event is live once created; guests receive nothing until you send invitations; each invitation costs the shown price plus GST*. Edits create a new version and need a new approval. The write tools check the approval themselves, not only the graph.

# 8. Persistence, security and errors

- MongoDB (agent database): checkpoints, `agent_threads`, `agent_messages`, `agent_runs`, `agent_run_locks` (expiring), `agent_approvals`.
- One active run per thread; a thread belongs to one user.
- Identity never comes from the conversation. No secrets in state or logs. Retention for messages still to be decided.

| Error | Action |
|---|---|
| Model output invalid or model down | One more attempt, then rules; suggestions are simply left out |
| Value the platform would refuse | Ask the user, with the reason |
| Backend timeout or 5xx | Retry up to twice with backoff |
| Backend 4xx or 403 | No retry; ask the user or stop |
| Partial execution | Keep what was created, resume only the failed steps, never a second event |

# 9. Open decisions

1. Which model runs in production (the backend is on Render; a local Ollama will not be there).
2. A backend endpoint giving an organizer their own rate and GST.
3. Idempotent session creation in the backend.
4. How long agent messages are kept.
