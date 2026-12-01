# LGPSM Agentic AI

Python service for LGPSM, built with FastAPI and LangGraph.

## What works today (playbook version 2, phases 1–9)

- **Root graph:** conversation subgraph, then planning subgraph once the requirements are complete; planning returns to the questions
  when something has to be put right (at most three times in a run).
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
- **Restrictions:** the assistant only plans new events. Payments and billing, passwords, personal data, accounts, invitations,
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
- **Persistence:** MongoDB checkpoints and agent records (threads, messages, runs, approvals, writes), one active run per thread.

Not built yet: execution (10), chat screens (11), hardening (12). **Nothing is created from a conversation yet:** the write tools
are tested on their own, and nothing in the graph or the API calls them.

## HTTP API

All agent routes need `Authorization: Bearer <LGPSM access token>`. The token is checked by asking the backend who it belongs to;
it is never stored or logged.

| Request | Purpose |
|---|---|
| `POST /api/agent/threads` `{"message": "...", "organizer_id": "..."}` | Start a conversation (`organizer_id` is optional, administrators only) |
| `POST /api/agent/threads/{thread_id}/messages` `{"answers": {"start_time": "18:00"}, "message": "..."}` | Answer the questions (by id), type a message, or both; or ask something new |
| `GET /api/agent/threads/{thread_id}` | Where it stands, with the messages |
| `GET /api/agent/approvals/{approval_id}` | One plan version and its status |
| `POST /api/agent/approvals/{approval_id}` `{"decision": "approve"}`, or `"reject"`, or `{"decision": "edit", "change": "..."}` | Decide on that exact version (same effect as answering the question) |
| `GET /api/health` | Health check |
| `POST /api/chat` | Old plain model chat, without sign-in or restrictions. **Off** unless `AGENT_ENABLE_PLAIN_CHAT=true`; local development only |

The reply holds `thread_id`, `status`, `reply` (text to show), `intent`, `collected` (what is known so far), `questions`,
`missing_fields`, `plan`, `approval` (`approval_id`, `revision`, `status`), `error` and `restricted`. Each question is:

```json
{"id": "start_time", "header": "Start time", "type": "time", "text": "What time does it start?",
 "options": [{"value": "10:00", "label": "10:00 AM"}], "allow_custom": true, "required": true}
```

Send an option's `value`, or the typed text, under the question's `id`.
Errors: 401 sign in again, 403 not allowed (check-in staff cannot create events), 404 not your conversation, 409 a decision for an earlier version or already made, previous message
still running or answers sent when nothing was asked, 422 invalid request or an answer to a question that was not asked, 429 too many requests, 503 backend or database unavailable.

**Where the backend is:** `AGENT_LGPSM_BACKEND_BASE_URL`. The default is the deployed server; point it at a local or test backend
while developing, because users' tokens are sent there and the write tools create events there.

## Design documents

- `design/ARCHITECTURE.md`: business rules, layers, workflow, backend calls, open decisions.
- `design/PLAYBOOK.md`: phases, acceptance gates and prompts.
- `python design/build_documents.py` makes the Word and PDF copies in `docs/` (ignored by git; needs pandoc and Google Chrome).

When the platform's rules change, update these two files in the same change as the code.

While `status` is `awaiting_approval`, send the chosen option's `value` as the answer to `approval` (it names the plan version), or a
change as `message`. A typed "yes" or "approve" decides nothing.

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
| `approved` | `event_plan` holds the approved plan. Nothing is created yet (phase 10). |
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
- `app/graph/`: state, root graph, `conversation/`, `planning/` (with `validation.py`), `review/` (approval and edits); `execution/` is a
  placeholder.
- `app/schemas/`: requirement, plan, chat and persistence models.
- `app/prompts/`: prompts (intent, extraction, description suggestion; the rest are placeholders).
- `app/persistence/`: MongoDB checkpointer, repositories and indexes.
- `app/services/`: model access, platform access, policy and privacy rules, billing rates, API replies, agent, thread and approval services.
- `app/utils/`: date, time and phone reading, errors.
- `app/tools/custom/`: the backend client, read tools and the event and session write tools; `app/tools/mcp/`: placeholders.
- `design/`: architecture, playbook and the target workflow.
- `tests/`, `notebooks/`.

## Development

Install `requirements.txt` (Python 3.12), copy `.env.example` to `.env` and adjust it, then run
`uvicorn app.main:app --reload`. API documentation is at `/docs`.

Needs for the real flow: MongoDB (`AGENT_MONGO_URI`) and Ollama with `AGENT_LLM_MODEL`.

### Tests

```bash
pytest                                                   # no model or database needed
AGENT_TEST_MONGO_URI=mongodb://localhost:27017 pytest    # adds the database tests (throw-away database, dropped afterwards)
# also runs the real backend locally in test mode (its .env is not read): checks the read and write tools, creating each approved
# plan on it, with lost answers and repeats
AGENT_TEST_BACKEND_DIR=../Project/Backend/LGPSM-backend AGENT_TEST_MONGO_URI=mongodb://localhost:27017 pytest
ruff check app tests
```

### Try the conversation

```bash
python notebooks/notebook_support.py            # in the terminal, against the stand-in backend; add --model to use Ollama
```

Pick an option by its number or type an answer. Nothing is sent anywhere and nothing is created.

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
- **Retention is not set:** nothing expires except thread locks (write records must not). Messages contain user text; decide a retention period before
  production.
