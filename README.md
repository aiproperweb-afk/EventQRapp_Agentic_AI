# LGPSM Agentic AI

Python service for LGPSM, built with FastAPI and LangGraph.

## Current functionality

The existing chat endpoint (`POST /api/chat`) sends a message through a
single-node LangGraph conversation graph to the configured Ollama model.
`GET /api/health` reports service health. The other architectural modules
are structural placeholders; planning, review, execution, and tools are not
implemented yet. The root event-agent graph uses MongoDB-backed LangGraph
checkpoints. Agent thread, message, run, and approval records are stored in
MongoDB, and the service serializes active runs per thread.

Set `AGENT_MONGO_URI` and `AGENT_MONGO_DATABASE_NAME` to configure MongoDB.
The defaults are `mongodb://localhost:27017` and `lgpsm_agent`.

## Project layout

- `app/api/`: HTTP routes.
- `app/core/`: application configuration and shared infrastructure.
- `app/graph/`: graph state and the conversation, planning, review, and
  execution graph areas.
- `app/schemas/`: request, response, and workflow data models.
- `app/services/`: LLM and application service integrations.
- `app/tools/`: custom LGPSM and external MCP tool areas.
- `app/prompts/`: prompt module areas for future workflow steps.
- `app/persistence/`: MongoDB checkpointer and repositories for threads,
  messages, runs, and approvals.
- `app/utils/`: shared helpers.
- `tests/`: tests grouped by API, graphs, workers, tools, services, and schemas.

## Development

Install dependencies from `requirements.txt`, then start the API with
`uvicorn app.main:app --reload` from this directory. Interactive API
documentation is available at `/docs`.

Run the test suite with `pytest`.

## Visualize Phase 3

Install `requirements.txt`, open `notebooks/phase3_persistence.ipynb` in VS Code,
and select the Python environment where those dependencies are installed. Run
the cells from top to bottom. The notebook uses an in-memory checkpointer and
repositories, so it needs neither Ollama nor a MongoDB server; its sample data
is discarded when the notebook kernel stops. The diagram image renderer needs
an internet connection.
