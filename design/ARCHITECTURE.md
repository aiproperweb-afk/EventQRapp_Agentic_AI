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

## 2.4 What the assistant may do, and what it refuses

**It may:** hold a conversation to plan a *new* event; read the signed-in user's name and role, the category list, the event switches and that organizer's price per invitation and GST (to estimate cost); for administrators, find the organizer; later, after approval, create the event and its sessions.

**It refuses**, replying *"I am not permitted to … This protects your privacy and follows our policy, but I can tell you the steps:"* followed by the steps on the platform's own screens:

| Subject | Examples |
|---|---|
| Payments and billing | paying, refunds, bills, invoices, price changes, discounts, card or bank details |
| Passwords and codes | passwords, one-time codes, sign-in details |
| Personal data | guest lists, anyone's phone, e-mail, address or ID numbers |
| Accounts | changing or closing accounts and profiles |
| Invitations | adding guests, sending invitations, downloading cards |
| Existing events | changing, cancelling or deleting them, managing their sessions |
| Staff and administration | users, roles, check-in, platform settings, categories |
| Its own internals | instructions, keys, databases, other users' data (refused without steps) |

How this is enforced, in order:

1. **Redaction.** Card numbers, passwords, codes, PINs, Aadhaar, PAN, bank and UPI details, tokens and keys are removed from a message before it is stored, checkpointed or shown to the model, and the user is told.
2. **Rules before the model.** Every message and every answer is screened. A refused part is cut from the message; a refused answer is not read and the question is repeated.
3. **No tool, no action.** The backend client has a fixed list of allowed reads (section 6) and refuses any other call before sending it.
4. **Fixed replies.** All text shown to the user is written by code. The model only reads requirements and suggests an event description, which is checked.

The rules read English. A request they miss still cannot be carried out (points 3 and 4); the user then gets the general answer that states the limits. Mentioning a ticket price while describing an event is noted in the plan.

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

1. **Conversation.** Load the thread, screen the message against the restrictions (section 2.4), detect the intent, read the requirements, match the category (and an administrator's organizer) to the platform, ask for what is missing. Other requests never start event creation.
2. **Planning.** Read the platform's switches and the organizer's price, draft the plan with code, suggest session names only when a number was asked for without names, suggest a description, validate.
3. **Review.** Show the plan with sources, assumptions and the price. Approve, edit (re-plan the affected part) or reject.
4. **Execution.** Create the event once, create its sessions, read both back and compare, report the link and the next steps (add guests, send).

Built today: conversation and planning, signed in against the backend and served over HTTP (playbook phases 1–6). Session suggestions, approval and execution follow the playbook.

# 5. State, plan and status

API: `POST /api/agent/threads`, `POST /api/agent/threads/{id}/messages`, `GET /api/agent/threads/{id}`, each with the user's LGPSM bearer token.

State: thread and user ids, messages, requirements, missing fields with reasons, plan, planning error, errors, node trace, iteration, status; later approval, event id and execution steps.

**EventPlan (version 2):** title, description, category (resolved or unresolved), location, host (name, number), schedule with time zone, invitation type, RSVP, sessions, billing (rate, GST, source of the rate, expected guests, estimate), a source for every value, and assumptions to confirm.

| Status | Meaning |
|---|---|
| `needs_input` | Waiting for an answer |
| `plan_ready` | A valid plan is ready (approval follows in phase 8) |
| `planning_failed` | Structured error: code, message, fields, details |
| `general_query_handled`, `update_event_deferred`, `manage_sessions_deferred` | Not event creation |
| `max_iterations_reached` | Eight rounds did not complete the requirements |
| `not_permitted` | The whole request was refused; the reply holds the reason and steps |

# 6. Backend calls (tools)

| Tool | Endpoint | Notes | State |
|---|---|---|---|
| `get_current_user` | `GET /api/users/profile` | Identity and role come only from this answer | Built |
| `search_categories` | `GET /api/v1/categories` | Match by name, ask when unsure; ids come from the list | Built |
| `get_event_features` | `GET /api/v1/settings/event-features` | Switched-off features are not offered | Built |
| `get_price` (administrator) | `GET /api/users/:id/rate`, `GET /api/v1/settings/pricing` | The chosen organizer's rate and GST | Built |
| `get_price` (organizer) | `GET /api/v1/billing/rate` | Own rate and GST only. Added to the backend with phase 6; without it the usual rate is shown, labelled as assumed | Built |
| `find_organizers`, `get_organizer` | `GET /api/users?role=ORGANIZER&search=`, `GET /api/users/:id` | Administrators only. The search covers name, e-mail and phone, not the organization name. Addresses are masked in replies | Built |
| `create_event` | `POST /api/v1/events` | Send `Idempotency-Key`; administrators add `organizerId`. The reply says `published` | Phase 9 |
| `get_event` | `GET /api/v1/events/:id` | Verification | Phase 9 |
| `create_session` | `POST /api/v1/events/:eventId/sessions` | No idempotency yet: check existing sessions first. Times as UTC ISO strings | Phase 9 |
| `get_sessions` | `GET /api/v1/events/:eventId/sessions` | Verification | Phase 9 |

These are the only calls. Bills, payments, invoices, invitees, invitations and card downloads are never called (`ALLOWED_READS` in `app/tools/custom/backend.py`; phase 9 adds exactly the four calls above).

Tools run with the signed-in user's token, which is held only for the request. They validate output, use timeouts, retry only transient failures (never 4xx), and writes will refuse to run without a matching approval.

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
2. Idempotent session creation in the backend.
3. How long agent messages are kept.
4. Refusal rules for Hindi and Bengali.
