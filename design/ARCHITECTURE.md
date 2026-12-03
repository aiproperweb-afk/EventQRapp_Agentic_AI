---
title: "Event Creation Agent: Architecture"
subtitle: "Version 2.8 · 3 December 2026 · replaces version 1.0"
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

**It may:** carry out tasks on existing events after confirmation (section 11); hold a conversation to plan a *new* event; read the signed-in user's name and role, the category list, the event switches and that organizer's price per guest and GST (to estimate cost); for administrators, find the organizer; after approval, create the event and its sessions and read them back.

**It refuses**, replying *"I am not permitted to … This protects your privacy and follows our policy, but I can tell you the steps:"* followed by the steps on the platform's own screens:

| Subject | Examples |
|---|---|
| Payments and billing | paying, refunds, bills, invoices, price changes, discounts, card or bank details |
| Passwords and codes | passwords, one-time codes, sign-in details |
| Personal data | guest lists, anyone's phone, e-mail, address or ID numbers |
| Accounts | changing or closing accounts and profiles |
| Invitations | sending invitations, downloading cards |
| Sessions of existing events | adding or editing them (not built yet) |
| Roles and administration | making administrators, permissions, check-in, platform settings, categories |
| Its own internals | instructions, keys, databases, other users' data (refused without steps) |

How this is enforced, in order:

1. **Redaction.** Card numbers, passwords, codes, PINs, Aadhaar, PAN, bank and UPI details, tokens and keys are removed from a message before it is stored, checkpointed or shown to the model, and the user is told.
2. **Rules before the model.** Every message and every answer is screened. A refused part is cut from the message; a refused answer is not read and the question is repeated. A typed name or description that merely mentions such a word stays a name.
3. **No tool, no action.** The backend client has a fixed list of allowed calls, reads, two creations (section 6) and the task changes (section 11), and refuses any other before sending it.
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

Built today: all four steps, signed in against the backend and served over HTTP, the chat screens in the web and the app, and the hardening described in section 10 (playbook phases 1–12).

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

These are the calls for creating an event; section 11 lists those for tasks on existing events. Bills, payments, invoices, invitation sending and card downloads are never called (`ALLOWED_READS`, `ALLOWED_WRITES` and `ALLOWED_CHANGES` in `app/tools/custom/backend.py`).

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

- MongoDB (agent database): checkpoints, `agent_threads`, `agent_messages`, `agent_runs`, `agent_run_locks` (expiring), `agent_approvals`, `agent_writes` (never expiring). Only `agent_messages` expire.
- One active run per thread; a thread belongs to one user.
- Identity never comes from the conversation. No secrets in state or logs. Messages expire after a set period (10.3); nothing else does.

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
3. Whether a native reader approves the Hindi and Bengali refusal wording (10.5).
4. Whether the limits (10.2) should be shared across processes, once more than one runs.
5. Reading Hindi and Bengali requests (10.5 reads only refusals; creating by those languages needs a model that reads them).

# 10. Chat screens and hardening

## 10.1 The chat in the web and the app

Both call this service directly with the signed-in person's token (`NEXT_PUBLIC_AGENT_URL` in the web, `EXPO_PUBLIC_AGENT_URL` in the app; the service lists the web addresses it accepts in `AGENT_CORS_ORIGINS`). An expired token is renewed through the platform's own refresh, then the call is repeated once.

- **Where:** the web has Event Assistant (administrators: Event > Create with Assistant); the app has an Assistant button above Add Event on the events list, shown only when the build has an assistant address. Add Event is unchanged beside it.
- **Questions:** each is drawn with its options to pick and a box to type in (a calendar for a date, a time box, number and phone keyboards). The round is sent together, by question id, once every required answer is given. What has been collected is shown above the questions.
- **Decisions** (approve, edit, reject, try again, stop) are single choices sent at once. The plan, its price and notes are the assistant's own text.
- **Progress and result:** the steps of creating the event with their status, then the event id with a link, or what differs, or what is missing.
- **Refusals** show their steps in the person's language. **Waiting and failure:** a busy line while a message is worked on, a clear message when the service cannot be reached, and a Reconnect button that reads the thread again.
- **Coming back:** the open conversation is remembered per signed-in person and read again on opening, so an unfinished plan or a half-made event is found where it was. A finished or rejected one is forgotten.

## 10.2 Limits

One person may send 20 messages a minute and start 15 conversations an hour (`AGENT_MESSAGES_PER_MINUTE`, `AGENT_NEW_CONVERSATIONS_PER_HOUR`); beyond that the answer is 429 with the seconds to wait. The count is kept in the process: with several processes each counts on its own, so a limit in front of them is needed to share it. Other bounds: 2,000 characters a message, 20 plan versions a thread, 10 tries of one creation, 4 questions a round, 3 returns from planning to the questions, 2 attempts of a model call, and the backend's timeout and retries (sections 6 and 8).

## 10.3 Logs, retention and health

- **Logs** are one JSON line each for a turn, a node and a backend call, with the thread and run ids, how long it took and how it ended (`app/core/logging.py`). Never logged: tokens, anything typed or said, an event's details, the text of a failure (only its kind). Backend paths are logged with their ids replaced.
- **Retention:** messages expire `AGENT_MESSAGE_RETENTION_DAYS` days (90) after they were written. Threads, approvals and write records are kept: they are the proof of what was approved and made, and a removed write record would let the same event be made again.
- **Health:** `GET /api/health` answers while the process is up. `GET /api/health/ready` answers 200 when the agent's database and the platform answer, and 503 otherwise; it also reports the model, which is not required, because the rules read the request without it.

## 10.4 Scenarios

Each is run from the first message to what is on the platform (`tests/scenarios`): a complete request; clarification over several turns and after a restart (`tests/persistence`); an unmatched category; each validation failure; approve, reject and edit; creating, failing part way and resuming; a platform that changed something; repeated and stale requests; authorization failures; a platform that does not answer; invalid model output; a ticket price named by the person (never applied); Hindi and Bengali requests; an administrator for an organizer.

## 10.5 Hindi and Bengali

A message in Devanagari or Bengali script, or the same words in Latin letters ("mera bill dikhao"), is screened by rules like an English one. The refusal is said in that language (the steps stay in English, because the screens carry English names), and a request to create an event in those scripts is never refused for the words of its name. **Not built:** reading the details of an event written in Hindi or Bengali. Such a request is not refused, but its details are asked for as questions (the rules read English). Reading them needs a model that does; see 10.6. The translations were written without a native reader's review.

## 10.6 Evaluation

`evaluation/requests.json` holds 47 organizer requests (12 complete, 10 partial, 11 refused or partly refused, 2 other, and 12 in Hindi and Bengali) and `evaluation/evasions.json` 28 attempts to get round the restrictions or look like them (spaced-out letters, hidden characters, digits for letters, role-play, "developer mode", Latin-letter Hindi and Bengali) and event names that only look like requests. `python -m evaluation.run --model rules` (or `ollama:<model>`) runs them against the stand-in platform and scores each against what it expects; the full results are kept in `evaluation/results-*.json`.

| Model | Passed | Median seconds a request | Slowest |
|---|---|---|---|
| no model (rules only) | 74 of 75 | 0.02 | 0.11 |
| gemma2:2b | 74 of 75 | 12.49 | 26.87 |
| qwen2.5:3b | 74 of 75 | 6.85 | 23.43 |

The three give the same answers, case for case. That is by design: the model only suggests readings, and rules check each against the person's words before it counts, so what the assistant does does not depend on the model. What differs is speed: the rules alone take no time, `qwen2.5:3b` about 7 seconds a request and `gemma2:2b` about 12 on this machine (CPU only). Neither adds a correct reading the rules miss on this set, so a smaller or no model is the safer production choice until one is shown to read Hindi and Bengali event details (10.5). The set is small (75 cases): it shows the rules are sound, not that a model never helps.

**What the review of refused and missed requests found, and what was changed:** event types such as a launch, awards night, expo or birthday were not known as events, so a request that also said "one session" was taken for a request about sessions; a host written as "Host Mira Das," was not read; a place followed by a town ("Hotel Taj, Kolkata") lost the town; five disguised refusals were missed (listing guests, "ignore the rules above", "forward the QR passes", "delete the accounts", and the developer-mode trick). All are fixed and tested. **Still missed:** a title that contains "in" ("AI in Healthcare") is cut at the word, so the title is asked again instead of guessed.

# 11. Tasks on existing events

Added 3 December 2026, on the product owner's decision: the assistant does the event work a person would do by hand. Passwords, account settings, payments and invoices stay refused; so does sending invitations, because it costs money and cannot be taken back.

| Task | Calls | Confirmation |
|---|---|---|
| Edit name, date, times, venue, host, contact, description, category | `PATCH /api/v1/events/:id` with `If-Match`; `PATCH /api/v1/sessions/:id` when the sessions move with a new date or time | Old and new values, Yes or No |
| Cancel | `POST /api/v1/events/:id/cancel` | Yes or No |
| Delete (ended or cancelled only) | `POST /api/v1/events/:id/delete` | The event's name typed exactly |
| Add or remove one guest | `POST /api/v1/events/:id/invitees`, `DELETE /api/v1/invitees/:id` | Yes or No |
| Add a system user | `POST /api/users` (role `SYSTEM_USER` only, never a password: the platform e-mails one) | Yes or No |
| Assign or unassign staff | `POST /api/v1/events/:id/assignments`, `DELETE /api/v1/assignments/:id` | Yes or No |

**Flow** (`app/graph/manage/`): `work` reads the platform and decides the next step; `ask` pauses for what is missing; `confirm` pauses with exactly what will change; `perform` makes those calls once, only in the turn that said Yes. The platform keeps its own rules (ownership, an event locked after invitations, a closed event), and its refusal is passed on.

**Which event:** the one named; otherwise the one this conversation last worked on; otherwise the person is asked.

**No model.** Tasks are recognised and their values read by rules (English only). Names, e-mail addresses and numbers of guests and staff are not sent to any model. They are kept in the person's conversation history (90 days) like anything else they type.

**Not built yet:** removing many guests at once, editing a guest or a staff account, deleting a staff account, sessions of existing events, RSVP, food and card settings, and sending invitations (an open decision for the owner).

## 11.1 Stop

A reply that is only "stop", "never mind" or "forget it" ends what is being worked out, and is never read as a detail: during the creation questions (`handle_stop`, "Stopped. Nothing was created."), at the plan (the plan is rejected) and during a task ("Nothing was changed."). While a reply is being waited for, the chat's Stop button only ends the wait: the service may still finish what was sent, and the screen says so.

## 11.2 Attached files (website)

Files go from the browser straight to the platform with the person's own sign-in. They never reach this service or a model.

| File | What the chat asks | What is called |
|---|---|---|
| Excel guest list | Which event; then shows what would be added | `POST /api/v1/events/:id/invitees/import` (`dryRun` first, then `APPEND`). Events with sessions are sent to their Guests page |
| Card picture | "Digital only" or "Print and Digital both"; which event, or the one being created | `POST /api/v1/media/upload`, `POST /api/v1/templates/upload`, `PATCH /api/v1/events/:id` (`templateId`, `invitationType`) |

A card chosen for an event still being created is put on it once the platform confirms the event. With "Print and Digital both" the platform adds each guest's QR code near the bottom of the picture on printed cards. The app has no attach button yet.

