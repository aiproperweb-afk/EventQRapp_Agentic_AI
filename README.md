# LGPSM Agentic AI

Python service for LGPSM, built with FastAPI and LangGraph.

## Current functionality

The existing chat endpoint (`POST /api/chat`) sends a message through a
single-node LangGraph conversation graph to the configured Ollama model.
`GET /api/health` reports service health. The other architectural modules
are structural placeholders; planning, review, execution, tools, and
persistence are not implemented or wired into the application yet.

## Project layout

- `app/api/`: HTTP routes.
- `app/core/`: application configuration and shared infrastructure.
- `app/graph/`: graph state and the conversation, planning, review, and
  execution graph areas.
- `app/schemas/`: request, response, and workflow data models.
- `app/services/`: LLM and application service integrations.
- `app/tools/`: custom LGPSM and external MCP tool areas.
- `app/prompts/`: prompt module areas for future workflow steps.
- `app/persistence/`: future checkpoint and repository integrations.
- `app/utils/`: shared helpers.
- `tests/`: tests grouped by API, graphs, workers, tools, services, and schemas.

## Development

Install dependencies from `requirements.txt`, then start the API with
`uvicorn app.main:app --reload` from this directory. Interactive API
documentation is available at `/docs`.

Run the test suite with `pytest`.
