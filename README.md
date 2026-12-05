# LGPSM Agentic AI

Python service for LGPSM, built with FastAPI and LangGraph.

## What works today (playbook version 2, phases 1–12)

- **Root graph:** conversation subgraph, then planning subgraph once the requirements are complete, the review of the plan, and the
  execution of an approved one; planning returns to the questions when something has to be put right (at most three times in a run).
- **Validation:** every rule the platform applies is checked by code (`design/ARCHITECTURE.md` 4.1); a problem is asked again with
  its reason.
- **Suggested sessions:** when a number of sessions is asked for without names, "Suggest them" offers names from the model with
  times shared out by rule; used only when accepted.
- **No assumptions:** what the user says is taken and not asked again; everything else is asked as a question with options to pick
  or a box to type in, up to four at a time. Unclear values (a date without a year, "6:00", part of a name, anything only the
  model read) are offered to confirm. Answers are checked by rule. See `design/ARCHITECTURE.md` 2.5.
- **Details asked** (as in Add Event): title, category (and its kind), date, start and end, location, host name, 10-digit contact
  number, invitation type, RSVP and its last date, food preference and choices, one or several sessions, description; optionally
  the number of guests; administrators first name the organizer.
- **Planning:** one typed `EventPlan` built from the answers and the platform's settings, following its rules. Every value records
  whether the user or the platform set it.
- **Platform reads:** as the signed-in user: profile, categories, the administrator's switches, price and GST, organizers.
- **Price:** set only by the administrator and never taken from the user. There are no ticket tiers and no capacity.
- **Restrictions:** the assistant only plans and creates new events. Payments and billing, passwords, personal data, accounts, invitations,
  existing events, staff and settings are refused with the steps to do it yourself. Sensitive details typed by a user are removed
  before anything keeps them, and the backend client can make only a fixed list of calls. See `design/ARCHITECTURE.md` 2.4.
- **Approval:** the plan is shown with each value's source, the price and what approving means, and the decision is asked as a
  question (Approve, Edit, Reject). Approve and Reject count only as the option of that exact version. A change in words (or a picked
  detail) edits the plan, asks only what the change leaves open, and the new version needs its own approval. Old, repeated and other
  users' decisions are refused, and a platform change since the plan was shown makes a new version instead of an approval.
  `require_approval` (`app/graph/review/approvals.py`) is the check every write passes.
- **Write tools** (`app/tools/custom/`): `create_event`, `create_session`, `get_event`, `get_sessions`, as the signed-in user, only for
  an approved plan, sending only what was approved. A repeated call creates nothing twice: the event carries the same
  `Idempotency-Key`, sessions are looked for before they are sent, and every creation is recorded. See
  `design/ARCHITECTURE.md` 6.1, including the two cases only the backend can close.
- **Execution:** approving creates the event and then its sessions in the plan's order, reads them back and compares them with the
  approved plan; only what was read back is reported as created and matching. A failure keeps what was made and asks **Try again**
  (only the rest is sent) or **Stop here**; the same after a restart or a turn that died, and nothing is sent until the user
  chooses. The reply ends with the event id and the next steps in the app (guests, then paying for and sending invitations).
  See `design/ARCHITECTURE.md` 4.2.
- **Persistence:** MongoDB checkpoints and agent records (threads, messages, runs, approvals, writes), one active run per thread.

- **Chat screens:** the web (Event Assistant) and the app (Assistant button on the events list) call this service with the signed-in
  person's token and draw its questions, plan, approval, progress and result. See `design/ARCHITECTURE.md` 10.1.
- **Hardening:** per-person limits, structured JSON logs, message retention, readiness checks, Hindi and Bengali refusals (also in
  Latin letters), and a scenario suite and an evaluation set (`evaluation/`). See `design/ARCHITECTURE.md` 10.

Not built: reading the details of an event written in Hindi or Bengali (the refusals are), and the optional venue lookup.
**Approving a plan creates a real event** on the backend the service points at.

## HTTP API

All agent routes need `Authorization: Bearer <LGPSM access token>`. The token is checked by asking the backend who it belongs to;
it is never stored or logged.

| Request | Purpose |
|---|---|
| `POST /api/agent/threads` `{"message": "...", "organizer_id": "..."}` | Start a conversation (`organizer_id` is optional, administrators only) |
| `POST /api/agent/threads/{thread_id}/messages` `{"answers": {"start_time": "18:00"}, "message": "..."}` | Answer the questions (by id), type a message, or both; or ask something new |
| `GET /api/agent/threads` | Your own saved conversations, newest first (while their messages are kept) |
| `GET /api/agent/threads/{thread_id}` | Where it stands, with the messages |
| `GET /api/agent/approvals/{approval_id}` | One plan version and its status |
| `POST /api/agent/approvals/{approval_id}` `{"decision": "approve"}`, or `"reject"`, or `{"decision": "edit", "change": "..."}` | Decide on that exact version (same effect as answering the question) |
| `GET /api/health` | Liveness: the process is up |
| `GET /api/health/ready` | Readiness: 200 when the agent's database and the platform answer (the model is reported, not required), else 503 |
| `POST /api/chat` | Old plain model chat, without sign-in or restrictions. **Off** unless `AGENT_ENABLE_PLAIN_CHAT=true`; local development only |

The reply holds `thread_id`, `status`, `reply` (text to show), `intent`, `collected` (what is known so far), `questions`,
`missing_fields`, `plan`, `approval` (`approval_id`, `revision`, `status`), `event_id`, `execution` (while and after creating: `steps`
with their status and attempts, `differences`, and `checked`, whether it was read back), `error` and `restricted`. Each question is:

```json
{"id": "start_time", "header": "Start time", "type": "time", "text": "What time does it start?",
 "options": [{"value": "10:00", "label": "10:00 AM"}], "allow_custom": true, "required": true}
```

Send an option's `value`, or the typed text, under the question's `id`.

**Tasks on existing events** (edit, cancel, delete, guests, staff) use the same calls: the questions come with status `needs_input`, the
confirmation is the question `task_confirm`, and the task ends with status `task_done` and what happened in `reply`.
Errors: 401 sign in again, 403 not allowed (check-in staff cannot create events), 404 not your conversation, 409 a decision for an earlier version or already made, previous message
still running or answers sent when nothing was asked, 422 invalid request or an answer to a question that was not asked, 429 too many requests, 503 backend or database unavailable.

**Browsers:** only the addresses in `AGENT_CORS_ORIGINS` may call this service. **Limits:** 20 messages a minute and 15 new
conversations an hour for each person (429 with `Retry-After`; counted per process).

**Where the backend is:** `AGENT_LGPSM_BACKEND_BASE_URL`. The default is the deployed server; point it at a local or test backend
while developing, because users' tokens are sent there and approving a plan creates events there.

## Design documents

- `design/ARCHITECTURE.md`: business rules, layers, workflow, backend calls, open decisions.
- `design/PLAYBOOK.md`: phases, acceptance gates and prompts.
- `python design/build_documents.py` makes the Word and PDF copies in `docs/` (ignored by git; needs pandoc and Google Chrome).

When the platform's rules change, update these two files in the same change as the code.

While `status` is `awaiting_approval`, send the chosen option's `value` as the answer to `approval` (it names the plan version), or a
change as `message`. A typed "yes" or "approve" decides nothing.

While `status` is `execution_paused`, send the chosen option's `value` as the answer to `execution` (Try again or Stop here). When it
carries no question (the turn that was creating it failed), send any message to be asked. A reading made while a run is creating
says `in_progress`.

## Using the service from code

```python
from app.services.agent_service import agent_service

result = agent_service.invoke({"thread_id": "t1", "user_id": "<authenticated user id>", "user_request": "Host an AI Summit in Goa"})
```

Without a `platform` argument the agent cannot ask the backend: the category stays unmatched and the price is marked as assumed.

| `status` | Meaning |
|---|---|
| `needs_input` | Paused; `__interrupt__[0].value` holds `questions`, `collected`, `missing_fields` and `question` (as text). Reply on the same thread with `answers={...}` and/or `user_request`. |
| `awaiting_approval` | Paused on a plan; `__interrupt__[0].value` holds `plan`, `approval`, the question (`approval`, or `edit_request` after Edit) and the summary as text. |
| `completed` | The event and sessions are on the platform and were read back matching the plan; `event_id` holds the event. |
| `completed_with_differences` | Created and read back, but something differs; the reply and `execution.differences` say what. |
| `execution_paused` | A step failed or was interrupted; `__interrupt__[0].value` holds the question `execution` (Try again, Stop here). |
| `execution_stopped` | Ended before everything was created and checked; the reply says what is on the platform. |
| `approved` | Approved without a signed-in `platform` (code, notebooks): nothing was created. |
| `rejected` | The plan was discarded. |
| `planning_failed` | `planning_error` holds `code`, `message`, `fields`, `details`: a problem remained after three returns to the questions, or the data was unusable. |
| `general_query_handled`, `update_event_deferred`, `manage_sessions_deferred` | Not an event-creation request. |
| `max_iterations_reached` | Four rounds in a row added nothing, or thirty rounds passed. |
| `not_permitted` | The request is something the assistant does not do; `reply` says why and gives the steps. |

Run records are `waiting` (paused for an answer or a decision), `completed` or `failed`. A new request after a finished one starts with empty
requirements. `user_id` is required and must come from authentication, never from the conversation.

## Project layout

- `app/api/`: HTTP routes.
- `app/core/`: application configuration.
- `app/graph/`: state, root graph, `conversation/`, `planning/` (with `validation.py`), `review/` (approval and edits), `execution/`
  (creating, reading back, reporting).
- `app/schemas/`: requirement, plan, chat and persistence models.
- `app/prompts/`: prompts (intent, extraction, description suggestion; the rest are placeholders).
- `app/persistence/`: MongoDB checkpointer, repositories and indexes.
- `app/services/`: model access, platform access, policy and privacy rules, billing rates, API replies, agent, thread and approval services.
- `app/utils/`: date, time and phone reading, errors.
- `app/tools/custom/`: the backend client, read tools and the event and session write tools; `app/tools/mcp/`: placeholders.
- `evaluation/`: the evaluation set, its runner and the saved results.
- `design/`: architecture, playbook and the target workflow.
- `tests/`, `notebooks/`.

## Development

Install `requirements.txt` (Python 3.12), copy `.env.example` to `.env` and adjust it, then run
`uvicorn app.main:app --reload`. API documentation is at `/docs`.

Needs for the real flow: MongoDB (`AGENT_MONGO_URI`) and Ollama with `AGENT_LLM_MODEL`.

**Production model (Google AI):** set `AGENT_LLM_PROVIDER=google`, `AGENT_PRODUCTION_LLM_API_KEY` (in the host's environment, never in a file
in the repository) and `AGENT_LLM_MODEL` (a Google model name; the default is an Ollama one and is refused). The model only reads the
request and suggests wording; each reading is checked by rules against the person's words, and what it is sent has had passwords, card
numbers, codes and ID numbers removed. It is never sent a token, a price or platform data. If a call fails or is out of quota the rules
carry on. Check the Google AI terms on data use before real organizers' requests go to it. `/api/health/ready` reports the model as
configured without calling Google. Check the key and model name with `python -m app.check_model` (it makes one real call): the chat
itself does not show a failed model.

### Tests

```bash
pytest                                                   # no model or database needed
AGENT_TEST_MONGO_URI=mongodb://localhost:27017 pytest    # adds the database tests (throw-away database, dropped afterwards)
# also runs the real backend locally in test mode (its .env is not read): checks the read and write tools and the execution of
# approved plans, with lost answers, turns that die and repeats
AGENT_TEST_BACKEND_DIR=../Project/Backend/LGPSM-backend AGENT_TEST_MONGO_URI=mongodb://localhost:27017 pytest
ruff check app tests evaluation
python -m evaluation.run --model rules                   # the evaluation set, no model (or --model ollama:gemma2:2b)
```

### Try the conversation

```bash
python notebooks/notebook_support.py            # in the terminal, against the stand-in backend; add --model to use Ollama
```

Pick an option by its number or type an answer. Nothing is sent anywhere: an approved plan is created only inside the stand-in.

### Notebooks (visual checks)

Open `notebooks/root_workflow_alignment.ipynb` with the `.venv` kernel; each notebook links to the others. Diagrams are drawn
locally from the compiled graphs (dashed = conditional, orange = loops back). The model is switched off by default so results repeat;
call `use_model(True)` to use Ollama. No MongoDB or internet is needed.

## Persistence notes

- Collections: `agent_threads`, `agent_messages`, `agent_runs`, `agent_run_locks`, `agent_approvals`, `agent_writes`, plus the
  checkpointer's own. Indexes are created on first use (`app/persistence/indexes.py`).
- The agent database is separate from the LGPSM business data; this service never touches the platform's database (events and
  sessions are created through the backend). Give it its own database user.
- **Keep `agent_writes`:** a record that is removed would let the same event or session be created again.
- **Retention:** messages expire after `AGENT_MESSAGE_RETENTION_DAYS` (90); thread locks expire; threads, approvals and write records do not. Messages contain what people typed: shorten the period if the policy asks for it.
# Whatsapp_Automation_Agent
