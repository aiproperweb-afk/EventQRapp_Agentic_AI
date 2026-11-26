# LGPSM Agentic AI

Python service for LGPSM, built with FastAPI and LangGraph.

## What works today (playbook version 2, phases 1–5)

- **Root graph:** conversation subgraph, then planning subgraph once the requirements are complete.
- **Conversation:** intent detection, requirement extraction, completeness check, clarification with interrupt/resume on the same
  thread. A model's value is kept only when the user's own words support it; a rule-based reading fills gaps and is the fallback.
- **Required details** (as in Add Event): title, category, date, location, host name, 10-digit contact number.
- **Planning:** one typed `EventPlan` following the platform's rules: entry session, invitation type, RSVP, and the price. Every
  value records whether the user confirmed it or the agent suggested it, and suggestions are listed as assumptions.
- **Price:** set only by the administrator. The plan shows it (platform default ₹3 per invitation + 18% GST until the agent reads
  the organizer's own figures in phase 6); a price from the user is never applied. There are no ticket tiers and no capacity.
- **Persistence:** MongoDB checkpoints and agent records (threads, messages, runs, approvals), one active run per thread.
- **HTTP:** `POST /api/chat` (plain model chat) and `GET /api/health`.

Not built yet: sign-in, agent API and platform reads (6), validation and sessions (7), approval (8), write tools (9), execution
(10), chat screens (11), hardening (12). **The agent flow has no HTTP endpoint yet** because there is no sign-in to take the user
from; call `AgentService` from code or the notebooks.

## Design documents

- `design/ARCHITECTURE.md`: business rules, layers, workflow, backend calls, open decisions.
- `design/PLAYBOOK.md`: phases, acceptance gates and prompts.
- `python design/build_documents.py` makes the Word and PDF copies in `docs/` (ignored by git; needs pandoc and Google Chrome).

When the platform's rules change, update these two files in the same change as the code.

## Using the service from code

```python
from app.services.agent_service import agent_service

result = agent_service.invoke({"thread_id": "t1", "user_id": "<authenticated user id>", "user_request": "Host an AI Summit in Goa"})
```

| `status` | Meaning |
|---|---|
| `needs_input` | Paused; `__interrupt__[0].value` holds `missing_fields`, `questions` and `question`. Send the answer on the same thread. |
| `plan_ready` | `event_plan` holds the plan. |
| `planning_failed` | `planning_error` holds `code`, `message`, `fields`, `details`. |
| `general_query_handled`, `update_event_deferred`, `manage_sessions_deferred` | Not an event-creation request. |
| `max_iterations_reached` | Five rounds did not complete the requirements. |

Run records are `waiting` (paused for an answer), `completed` or `failed`. A new request after a finished one starts with empty
requirements. `user_id` is required and must come from authentication, never from the conversation.

## Project layout

- `app/api/`: HTTP routes.
- `app/core/`: application configuration.
- `app/graph/`: state, root graph, `conversation/`, `planning/`; `review/` and `execution/` are placeholders.
- `app/schemas/`: requirement, plan, chat and persistence models.
- `app/prompts/`: prompts (intent, extraction, planning; the rest are placeholders).
- `app/persistence/`: MongoDB checkpointer, repositories and indexes.
- `app/services/`: model access, billing rates, agent, thread and approval services.
- `app/utils/`: date, time and phone reading, errors.
- `app/tools/`: placeholders for backend and MCP tools.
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
ruff check app tests
```

### Notebooks (visual checks)

Open `notebooks/root_workflow_alignment.ipynb` with the `.venv` kernel; each notebook links to the others. Diagrams are drawn
locally from the compiled graphs (dashed = conditional, orange = loops back). The model is switched off by default so results repeat;
call `use_model(True)` to use Ollama. No MongoDB or internet is needed.

## Persistence notes

- Collections: `agent_threads`, `agent_messages`, `agent_runs`, `agent_run_locks`, `agent_approvals`, plus the checkpointer's own.
  Indexes are created on first use (`app/persistence/indexes.py`).
- The agent database is separate from the LGPSM business data; this service never writes event, session or ticket collections. Give
  it its own database user.
- **Retention is not set:** nothing expires except thread locks. Messages contain user text; decide a retention period before
  production.
