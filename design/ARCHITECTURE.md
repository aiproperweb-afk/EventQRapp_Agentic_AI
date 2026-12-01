---
title: "Event Creation Agent: Architecture"
subtitle: "Version 2.5 · 1 December 2026 · replaces version 1.0"
---

# 1. What changed since version 1

Version 1 was written before much of the current product. These are the corrections, checked against the backend, web and app code.

| Topic | Version 1 | Now |
|---|---|---|
| Money | Ticket tiers with prices the plan proposes | No ticket prices. The **administrator** sets one price per guest (default ₹3) and GST (default 18%); email invitations are free |
| Required details | Title, type, date, city, capacity | Title, type, date, location, **host name, 10-digit contact number**. No capacity |
| Publishing | Create a draft, approve again, publish | An event is **live when it is created**. There is no draft or publish step |
| Approvals | Two (plan, publish) | **One** (plan). Sending invitations stays a manual, paid step in the app |
| Sessions | Optional extras | Every event has at least one session; the user chooses one (`Entry Session`) or several |
| Missing details | Filled with suggested defaults | **Never assumed**: each is asked as a question to answer (section 2.5) |
| Card | Template worker, media upload | Standard (master) card by default; invitation type Digital, Print or Both |
| Workers | Four parallel model workers, model evaluator and optimiser | Code does category matching, scheduling and validation; the model only suggests wording and, when asked, session names |
| Runtime | LangGraph.js inside Express | Separate Python service (FastAPI, LangGraph) that calls the backend's API |

# 2. Business rules the agent must follow

## 2.1 Accounts

- **Administrator**, **organizer** and **system user** (check-in staff). Only administrators and organizers create events.
- An organizer is an *individual* or an *organization*. An organization's name and logo appear on invitations; it may add an unverified GST number.
- An administrator creating an event chooses the organizer it belongs to.

## 2.2 Price (set only by the administrator)

- **Email invitations are free.** A guest is billed **once**, when invited on WhatsApp (including Email + WhatsApp) or when their printed card is downloaded.
- Price per guest = the organizer's own rate if the administrator set one, otherwise the platform rate. Platform default **₹3**; an organizer rate can be ₹0–20. A new platform rate applies to events created from then on.
- **GST 18%** by default, changeable by the administrator; it applies to bills made from then on.
- The organizer pays (Razorpay) **before** a WhatsApp invitation is sent or a card is downloaded. When an administrator sends for an organizer, the organizer still pays for WhatsApp and the administrator chooses how: **Pay Now** (payment request, nothing sent until paid), **Pay Later** (sent now, due by the event's end, with reminders 3 days and 1 day before and when overdue) or **Payment Settled** (money received outside the app is recorded); an administrator's card downloads are not billed. Nothing is charged for WhatsApp while the server cannot send it.
- Creating an event costs nothing.
- Bill = guests × rate, rounded to paise, plus GST rounded to paise. Example: 80 guests → ₹240.00 + ₹43.20 = ₹283.20.

The agent may **show** the price and an estimate. It never accepts a price from the user or the model.

## 2.3 An event

| Field | Rule | Agent behaviour |
|---|---|---|
| Title | Required, 3–50 characters (a chosen card design may allow fewer; the agent chooses none) | Ask |
| Category (and subcategory where it has them) | Required; managed by the administrator | Ask for the type; match it to the catalogue |
| Location | Required for a physical event, up to 50 characters | Ask |
| Host name | Required, up to 100 characters | Ask |
| Contact number | Required, 10 digits | Ask |
| Start and end | Not in the past; end after start | Ask date, start and end; the time zone is the platform's (Asia/Kolkata) |
| Description | Optional, up to 180 characters | Ask: type one, none, or a suggestion the user must accept |
| Invitation type | Digital, Print, or Both | Ask |
| Card | Standard card, or the organizer's own uploaded design (Digital only) | Not chosen by the agent; the plan says to pick it in the app |
| RSVP | With a last date, not after the event ends; not for Print only; the administrator can switch the feature off | Ask, then ask the last date; not asked when it does not apply |
| Food preference | Optional, with at least one choice; not for Print only; can be switched off by the administrator | Ask, then ask the choices; not asked when it does not apply |
| Sessions | At least one, inside the event; the first one created is the primary (entry) session | Ask one or several; for several, ask names and times, or suggest names when a number was given. Confirm the order when the first listed is not the earliest |
| Expected guests | Not an event field | Optional question, only for the cost estimate; may be skipped |
| Entry rules (who may be admitted) | Add Event has defaults | Not asked; the plan says the defaults apply |

After invitations are sent or cards are made, an event can no longer be edited. Ended or cancelled events cannot change.

## 2.4 What the assistant may do, and what it refuses

**It may:** hold a conversation to plan a *new* event; read the signed-in user's name and role, the category list, the event switches and that organizer's price per guest and GST (to estimate cost); for administrators, find the organizer; after approval, create the event and its sessions and read them back.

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
2. **Rules before the model.** Every message and every answer is screened. A refused part is cut from the message; a refused answer is not read and the question is repeated. A typed name or description that merely mentions such a word stays a name.
3. **No tool, no action.** The backend client has a fixed list of allowed calls, reads and two creations (section 6), and refuses any other before sending it.
4. **Fixed replies.** All text shown to the user is written by code. The model only reads requirements and, when asked, suggests an event description or session names, which are checked and must be accepted.

The rules read English. A request they miss still cannot be carried out (points 3 and 4); the user then gets the general answer that states the limits. Mentioning a ticket price while describing an event is noted in the plan.

## 2.5 How the assistant asks (no assumptions)

1. **Read first.** Everything the user plainly says is taken, in any message, and is not asked again. Each round starts with "So far I have".
2. **Ask only the gaps.** Up to four questions at a time, in a fixed order. A question that depends on another waits for it (the RSVP date needs the event date; the session list needs the times). An administrator is first asked, alone, whose event it is.
3. **Choose or type.** Each question has an id, a short header, the text, a kind (choice, text, date, time, number, phone), options and whether typing is allowed. Options come from the platform (categories, organizers), the signed-in account (host names, own number) or fixed choices.
4. **Unclear is asked, not decided.** A date without a year, "next Friday", 03/04/2027, a time that could be morning or evening, a part of a category or organizer name, a likely event name, and anything only the model read are offered as options to confirm. An end before the start needs the user to say it is the next day.
5. **Answers are checked by rule**, without the model. One that cannot be used is asked again with the reason. A typed reply that could answer several open questions is not guessed.
6. **The model never supplies a value.** A suggested description or suggested session names are written only on request and enter the plan only when accepted.
7. **Suggested sessions.** Offered ("Suggest them") when the user asked for 1 to 12 sessions and named none. The model proposes names only; code shares the event out evenly (over its days, at least 15 minutes each, never across midnight). Names with numbers, people, prices or links, repeated names or the wrong count are not offered. The user uses them, lists their own, or declines.
8. **An end.** Four rounds in a row that add nothing, or thirty rounds, stop the conversation.

# 3. Architecture

| Layer | Responsibility | Must not |
|---|---|---|
| Model (Ollama today) | Read the user's words; write a description or session names when asked | Supply a value; decide facts, prices, identity or permissions; call APIs or databases |
| Graph (LangGraph) | Order of steps, interrupts, retries | Hold secrets; invent data |
| Rules (Python) | Grounding, dates, validation, billing display | Be overridden by the model |
| Tools | Typed calls to the backend as the signed-in user | Bypass the backend; retry blindly |
| Backend (Express) | Business rules, authorization, data, price | Know about the model |
| Agent database | Checkpoints, threads, messages, runs, approvals, write records | Hold the platform's business data |

Principles: the user's words and choices are the only source of event details, and the platform of its settings; every value shows which; one human approval before anything is written; everything resumable; bounded loops and retries.

# 4. Workflow (target)

![Target workflow](target-workflow.png){width=3.1in}

1. **Conversation.** Load the thread, screen the message and answers against the restrictions (section 2.4), detect the intent, take the answers and read the message, match the category (and an administrator's organizer) to the platform, write a description if one was asked for, ask for what is missing (section 2.5). Other requests never start event creation.
2. **Planning.** Read the platform's switches and the organizer's price, check every rule (section 4.1), build the plan with code from the answers. Anything the user can put right goes back to step 1 as a question, at most three times in one run.
3. **Review.** Show the plan with sources, notes and the price. Approve, edit or reject (section 7). An edit returns to step 1 for whatever it leaves open, then to step 2.
4. **Execution.** Create the event once, create its sessions, read both back and compare, report the event id and the next steps (add guests, send). See 4.2.

Built today: all four steps, signed in against the backend and served over HTTP (playbook phases 1–10). Chat screens (11) and hardening (12) follow.

## 4.1 Validation

Code only (`app/graph/planning/validation.py`). The conversation asks again with the reason; planning checks once more on the final details. Checked against the real backend by `tests/contract`.

| Detail | Rule |
|---|---|
| Title | 3–50 characters (the minimum is Add Event's) |
| Location, description | Up to 50 and 180 characters |
| Host name, session name | Up to 100, counted as the database counts them (an emoji takes two) |
| Contact number | 10 digits |
| Date and times | Readable; not in the past; end after start |
| RSVP | Last date between today and the end of the event |
| Food preference | 1–50 choices, each up to 30 characters |
| Sessions | 1–100; distinct names; description up to 500; inside the event; end after start; a date for each on events of several days |
| Session order | First listed starts first, or the user keeps their order |
| Type and kind | Still active in the platform's list |
| Organizer (administrators) | Still an active organizer |
| Expected guests | Up to 1,000,000 (the agent's limit; used only for the estimate) |

A card design's shorter title limit is not checked: no card is chosen, and the standard card has none. When the category list cannot be read, the plan says the type is not matched; it cannot be approved until it is checked.

## 4.2 Execution

Code only (`app/graph/execution/`); the model takes no part. It starts in the same turn as the approval, when the user is signed in (without a sign-in the plan stays `approved` and nothing is made).

1. **Create** the event, then each session in the plan's order (the first is the entry session), through the write tools (6). Each step has a status (`pending`, `done`, `failed`, `unknown`: it may have been made), the number of attempts and its key, read from the agent's write records, so they are the same after a restart.
2. **Read back** the event and its sessions and compare every detail the plan decides: status, name, description, type, organizer, location, host, contact, times, invitation type, RSVP and when it closes, food preference and choices, and each session (missing, repeated, at other times, or not in the plan). Success is reported only after this.
3. **Report** the event id and the next steps in the app: check the card design and entry rules, add guests, then pay for and send invitations (or download printed cards). Differences are listed as they are.

| When | What happens |
|---|---|
| A step fails | Nothing more is sent. The reply says where each step stands and why, and asks **Try again** or **Stop here** |
| Try again | Only what is not done is sent. Offered up to 10 times |
| Stop here | Ends. What is on the platform is read back and reported; if the event's request was never answered, the user is told to check before creating it again |
| Nothing can be done (the approval no longer holds; an unanswered event too old to repeat) | Ends the same way, without asking |
| Reading back fails | Not reported as success: Try again reads again |
| A turn dies, or the service restarts | The next message only asks. A step writes only in the turn whose reply asked for it (Approve or Try again), so a reply replayed by the graph never writes |

Only the offered option counts: typed words, another plan's option, or an option sent with a message resume nothing, and restricted requests are still refused. While a plan is unfinished the thread takes no new event. A long creation renews its hold on the thread before every step, and stops if another run has taken it. A plan approved before this existed is never created by itself.

# 5. State, plan and status

API: `POST /api/agent/threads` (a message), `POST /api/agent/threads/{id}/messages` (a message, `answers` by question id, or both), `GET /api/agent/threads/{id}`, and `GET`/`POST /api/agent/approvals/{id}` (one plan version; approve, edit or reject), each with the user's LGPSM bearer token. A reply that needs input carries the questions with their options and what has been collected; while and after creating, it also carries the event id and the steps.

State: thread and user ids, messages, requirements, missing fields with reasons, pending questions, readings waiting to be confirmed, what planning handed back and how often, plan, planning error, approval (id, version, status), execution (steps, rounds, failure, differences), event id, errors, node trace, question rounds, status. A turn that stops after the questions but before a plan (an expired sign-in, a restart) keeps the details, and the next message continues it.

**EventPlan (version 3):** title, description, category (resolved or unresolved), location, host (name, number), schedule with time zone, invitation type, RSVP, food preference, sessions, billing (rate, GST, source of the rate, expected guests, estimate), a source for every value (the user or the platform; nothing is "suggested"), and notes to read before creating.

| Status | Meaning |
|---|---|
| `needs_input` | Waiting for an answer |
| `awaiting_approval` | A valid plan is shown and a decision is asked |
| `approved` | Approved with no sign-in to create it with (code and notebooks only) |
| `execution_paused` | Creating stopped: Try again or Stop here is asked (4.2) |
| `completed` | Created, read back, and matching the approved plan |
| `completed_with_differences` | Created and read back; the differences are listed |
| `execution_stopped` | Ended before everything was created and checked |
| `in_progress` | A run is working on the thread |
| `rejected` | The plan was discarded |
| `planning_failed` | Structured error (code, message, fields, details): a problem remained after three returns to the questions, or the data was not usable at all |
| `general_query_handled`, `update_event_deferred`, `manage_sessions_deferred` | Not event creation |
| `max_iterations_reached` | The questions stopped getting anywhere (section 2.5) |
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
| `create_event` | `POST /api/v1/events` | Sends `Idempotency-Key`; administrators add `organizerId`. The reply says `published` | Built |
| `get_event` | `GET /api/v1/events/:id` | Only the event this approved plan created | Built |
| `create_session` | `POST /api/v1/events/:eventId/sessions` | No idempotency in the backend (6.1). Times as UTC ISO strings | Built |
| `get_sessions` | `GET /api/v1/events/:eventId/sessions` | Only for that event; up to 200 | Built |

These are the only calls. Bills, payments, invoices, invitees, invitations and card downloads are never called, and nothing is changed, cancelled or deleted (`ALLOWED_READS` and `ALLOWED_WRITES` in `app/tools/custom/backend.py`; the client can send only GET and POST).

Tools run with the signed-in user's token, which is held only for the request. They validate output, use timeouts, retry only transient failures (never 4xx), and writes refuse to run without a matching approval. An error says whether trying again can help (`retryable`) and whether something may have been created all the same (`may_have_happened`).

**What is sent** is built by code from the approved snapshot, as Add Event builds it: a description left out becomes the title; RSVP closes at 23:59 on the chosen last day, or when the event ends if that is earlier; the food question is "Dietary Preference"; entry rules and the card's printed details are Add Event's defaults; sessions admit once. No price, card design or logo is sent. The platform keeps no session description.

## 6.1 Writing once

The agent keeps one record for each thing it sets out to create (`agent_writes`: the event, and each session of the plan), claimed before the request is sent and never deleted. A record already done answers a repeat without calling the backend.

**Event.** The key is made from the approval id, so every attempt sends the same `Idempotency-Key` and the same body, and the backend answers a repeat with the first result. A timeout or server fault is repeated up to twice at once. The backend forgets a key after 24 hours, so after 23 hours an unanswered request is no longer repeated: the user is told to check in the app.

**Sessions.** They are made in the plan's order, the first being the entry session. Before sending, the event's sessions are read: one with the same name and times is taken as already made; the same name at other times stops with nothing added. A request is sent once. Without a usable answer the sessions are read again, and if it is not there, nobody may send it again for 2 minutes; then it is looked for once more first.

**Limits that only the backend can remove:** it forgets an event's key when the request fails with a server fault, so a fault after the event was saved (a lost database acknowledgement) could let a repeat make a second one; and a session request delayed beyond 2 minutes could arrive after it was sent again. Proposed: the existing `idempotent('sessions.create')` middleware on the session route (the agent already has a stable key per session), and the key stored on the event or session itself with a unique index.

# 7. Human approval

One approval, of an exact plan version, stored with its snapshot and a fingerprint of it (`agent_approvals`: `pending`, then `approved`, `rejected` or `superseded`).

**What is shown:** every detail with its source, the price per guest and GST (e-mail invitations are free), any estimate, the notes, that *the event is live once created; guests receive nothing until you send invitations*, and, to a signed-in user, that *approving creates the event straight away*.

**How it is decided**

| The user | Result |
|---|---|
| Picks **Approve** | The platform is checked again as it is now. Unchanged: approved, and created in the same turn (4.2). A figure or switch differs: a new version is shown. Something no longer allowed: it is asked about |
| Picks **Reject** | Discarded; the next message starts a new event |
| Picks **Edit** | Asked what to change: pick a detail (it is asked again) or type the change |
| Types a change | Screened like any message (2.4), read by rule into a typed patch. Only what it changes or leaves open is asked; the new version needs its own approval |
| Types "yes", "approve" or "reject" | Nothing is decided: Approve and Reject count only as the option, which names the version |
| Types a whole new event | Asked to reject the plan first |

Reading a change uses no model. A part that cannot be read is said, and a value with two readings is asked. A thread goes through at most 20 versions.

**Refused:** a decision for an earlier version, a second decision, and anyone else's (they are told it does not exist). A plan cannot be approved while the type list or the event settings cannot be read.

**A failed turn never decides later.** A run that fails halfway resumes where it stopped, with the reply it had already taken. Each reply is therefore tied to its turn: a replayed one is discarded, and the newer reply goes to the question asked again. A decision already saved stands.

**Before writing,** the tools call `require_approval`: the same user and thread, status `approved`, the latest version, an unaltered snapshot, and a platform that would still take it (start in the future, type and organizer active, same price and GST, nothing used switched off). They send only the snapshot it returns. Once the plan's event exists (known from the agent's own records), its sessions can be finished without the platform check, so that a price change or the start passing does not leave the event half made; the other checks stay, and the backend checks each request.

# 8. Persistence, security and errors

- MongoDB (agent database): checkpoints, `agent_threads`, `agent_messages`, `agent_runs`, `agent_run_locks` (expiring), `agent_approvals`, `agent_writes` (never expiring).
- One active run per thread; a thread belongs to one user.
- Identity never comes from the conversation. No secrets in state or logs. Retention for messages still to be decided.

| Error | Action |
|---|---|
| Model output invalid or model down | One more attempt, then rules; a missing description suggestion is said, and the user types one or none |
| Value the platform would refuse | Ask the user, with the reason |
| A turn fails during a decision | Nothing is decided; the decision is asked again |
| Backend timeout or 5xx | Reads, and the event request with its key: retry up to twice with backoff. A session request is sent once (6.1) |
| Backend 4xx or 403 | No retry; ask the user or stop |
| A write without a usable answer | Taken as neither done nor failed: the record stays, and 6.1 decides what may be sent again |
| Partial execution | Keep what was created, resume only the failed steps, never a second event (4.2) |

# 9. Open decisions

1. Which model runs in production (the backend is on Render; a local Ollama will not be there).
2. Idempotent session creation in the backend, and a lasting key on events (6.1).
3. How long agent messages are kept.
4. Refusal rules for Hindi and Bengali.
