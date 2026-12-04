"""Application service for persistent, serialized graph invocations."""

import logging
import re
import time
from typing import Any
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.types import Command
from pymongo.errors import ConnectionFailure

from app.core.logging import NodeLogger, log_context, log_event
from app.graph.graph import get_agent_graph
from app.graph.state import EventAgentState
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository
from app.persistence.thread_repository import ThreadRepository
from app.persistence.write_repository import WriteRepository
from app.services.agent_replies import build_reply, paused_status
from app.services.approval_service import ApprovalService, use_approvals
from app.services.platform import Platform, use_platform
from app.services.privacy import privacy_notice, redact
from app.services.thread_service import ThreadService
from app.services.write_service import use_writes
from app.utils.errors import AnswerError, PersistenceUnavailableError
from app.utils.turn import use_turn

# an option of a plan version ("approve:<id>")
_DECISION = re.compile(r"^(?:approve|edit|reject|keep):(?P<approval>[0-9a-f-]{36})$")
# option values the agent itself made (a decision on a plan version, a platform id): ids hold digits that can look like a personal
# number, so a value that is exactly one of these is left as it is
_OWN_VALUE = re.compile(r"(?:(?:approve|edit|reject|keep|retry|stop|do|drop):[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{24})")
log = logging.getLogger("app.agent")
_UNAVAILABLE = "The agent database cannot be reached. Check AGENT_MONGO_URI and that MongoDB is running."


class AgentService:
    """Invoke the event-agent graph with persisted thread and run metadata."""

    def __init__(
        self,
        graph: Any | None = None,
        thread_service: ThreadService | None = None,
        message_repository: MessageRepository | None = None,
        run_repository: RunRepository | None = None,
        approval_service: ApprovalService | None = None,
        write_repository: WriteRepository | None = None,
    ) -> None:
        self.graph = graph
        self._thread_service = thread_service
        self._message_repository = message_repository
        self._run_repository = run_repository
        self._approval_service = approval_service
        self._write_repository = write_repository

    # the repositories connect to the database, so they are made on first use, not when the module is imported
    @property
    def thread_service(self) -> ThreadService:
        if self._thread_service is None:
            self._thread_service = ThreadService(ThreadRepository())
        return self._thread_service

    @property
    def message_repository(self) -> MessageRepository:
        if self._message_repository is None:
            self._message_repository = MessageRepository()
        return self._message_repository

    @property
    def run_repository(self) -> RunRepository:
        if self._run_repository is None:
            self._run_repository = RunRepository()
        return self._run_repository

    @property
    def approvals(self) -> ApprovalService:
        if self._approval_service is None:
            self._approval_service = ApprovalService()
        return self._approval_service

    @property
    def writes(self) -> WriteRepository:
        if self._write_repository is None:
            self._write_repository = WriteRepository()
        return self._write_repository

    def invoke(
        self,
        state: EventAgentState,
        config: RunnableConfig | None = None,
        platform: Platform | None = None,
        answers: dict[str, str] | None = None,
    ) -> EventAgentState:
        """Run one turn of a thread and persist its thread, message, and run state.

        `user_id` must come from the caller's authentication, never from the conversation. When the thread is waiting for an answer,
        `user_request` is that answer and the same workflow continues; otherwise it starts a new run on the thread.
        `answers` replies to the questions the thread is waiting on, by question id (a message may come with them or instead).
        `platform` is how this run reads the backend as the signed-in user; without it the offline platform is used.
        """
        user_id = state.get("user_id")
        if not user_id:
            raise ValueError("An authenticated user_id is required.")
        thread_id = state.get("thread_id") or str(uuid4())
        invocation_state = {**state, "thread_id": thread_id, "user_id": user_id}
        # sensitive details are removed here, before the message is stored, checkpointed or shown to the model
        removed: list[str] = []
        if invocation_state.get("user_request"):
            invocation_state["user_request"], removed = redact(invocation_state["user_request"])
        clean_answers: dict[str, str] = {}
        for name, value in (answers or {}).items():
            clean_answers[name], found = (value, []) if _OWN_VALUE.fullmatch(value) else redact(value)
            removed += found
        safety = privacy_notice(list(dict.fromkeys(removed))) if removed else ""
        try:
            with use_platform(platform), use_approvals(self.approvals), use_writes(self.writes):
                result = self._run(thread_id, user_id, invocation_state, config, safety, clean_answers)
        except ConnectionFailure as exc:
            raise PersistenceUnavailableError(_UNAVAILABLE) from exc
        return result

    def conversations(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """The user's saved conversations, newest first, each named by what it began with.

        A conversation whose messages have expired has nothing left to show, so it is not listed.
        """
        try:
            threads = self.thread_service.list_for_user(user_id)
            titles: dict[str, str] = {}
            found: list[dict[str, Any]] = []
            # looked up a page at a time, so old expired conversations do not crowd out ones that can still be read
            for start in range(0, len(threads), limit):
                page = threads[start : start + limit]
                titles = self.message_repository.first_user_messages([t["thread_id"] for t in page])
                for thread in page:
                    default_title = " ".join(titles.get(thread["thread_id"], "").split())
                    if default_title:
                        custom_title = " ".join(str(thread.get("title") or "").split())
                        title = custom_title or default_title
                        found.append({"thread_id": thread["thread_id"], "title": title[:80], "updated_at": thread["updated_at"], "event_id": thread.get("event_id")})
                if len(found) >= limit:
                    break
            return found[:limit]
        except ConnectionFailure as exc:
            raise PersistenceUnavailableError(_UNAVAILABLE) from exc

    def rename_thread(self, thread_id: str, user_id: str, title: str) -> str | None:
        """Rename a conversation owned by `user_id`; returns the cleaned title or None if not found."""
        clean = " ".join(title.split())[:80]
        if not clean:
            return None
        try:
            updated = self.thread_service.repository.rename(thread_id, user_id, clean)
            return clean if updated else None
        except ConnectionFailure as exc:
            raise PersistenceUnavailableError(_UNAVAILABLE) from exc

    def delete_thread(self, thread_id: str, user_id: str) -> bool:
        """Delete a conversation owned by `user_id` along with its stored messages."""
        try:
            deleted = self.thread_service.repository.delete(thread_id, user_id)
            if deleted:
                self.message_repository.delete_for_thread(thread_id)
            return deleted
        except ConnectionFailure as exc:
            raise PersistenceUnavailableError(_UNAVAILABLE) from exc

    def read(self, thread_id: str, user_id: str) -> dict[str, Any] | None:
        """Where a thread of this user stands, with its messages; None when they have no such thread."""
        try:
            if self.thread_service.get(thread_id, user_id) is None:
                return None
            graph = self.graph if self.graph is not None else get_agent_graph()
            config = {"configurable": {"thread_id": thread_id}}
            snapshot = graph.get_state(config)
            state = dict(snapshot.values)
            interrupts = [i for task in snapshot.tasks for i in task.interrupts]
            if interrupts:
                state = {**state, **self._paused_state(graph, config), "status": paused_status(interrupts), "__interrupt__": interrupts}
            if (state.get("execution") or {}).get("status") == "due" and self.run_repository.is_held(thread_id):
                # being created right now: neither the old question nor "interrupted" is true
                state = {**state, "status": "in_progress", "__interrupt__": []}
            state["history"] = self.message_repository.list_for_thread(thread_id)
            return state
        except ConnectionFailure as exc:
            raise PersistenceUnavailableError(_UNAVAILABLE) from exc

    @staticmethod
    def _paused_state(graph: Any, config: dict[str, Any]) -> dict[str, Any]:
        """What the paused subgraph knows so far (until it finishes, the root state does not hold it)."""
        for task in graph.get_state(config, subgraphs=True).tasks:
            values = getattr(task.state, "values", None)
            if values:
                return dict(values)
        return {}

    @staticmethod
    def _asked(interrupts: list[Any]) -> list[dict[str, Any]]:
        value = interrupts[0].value if interrupts else None
        return value.get("questions") or [] if isinstance(value, dict) else []

    @staticmethod
    def _asked_approval(interrupts: list[Any]) -> str | None:
        """The approval the thread is waiting for a decision on."""
        value = interrupts[0].value if interrupts else None
        return (value.get("approval") or {}).get("approval_id") if isinstance(value, dict) else None

    @staticmethod
    def _readable(content: str, answers: dict[str, str], questions: list[dict[str, Any]]) -> str:
        """What the user sent, as it is kept in the history."""
        lines = [content] if content else []
        for question in questions:
            if question["id"] in answers:
                value = answers[question["id"]]
                label = next((o["label"] for o in question["options"] if o["value"] == value), value)
                lines.append(f"{question['header']}: {label}")
        return "\n".join(lines)

    def _run(
        self,
        thread_id: str,
        user_id: str,
        invocation_state: dict[str, Any],
        config: RunnableConfig | None,
        safety: str,
        answers: dict[str, str],
    ) -> EventAgentState:
        # refuses a thread that belongs to someone else before anything is read or written
        self.thread_service.get_or_create(
            thread_id,
            user_id,
            invocation_state.get("event_id"),
        )

        run_id = str(uuid4())
        self.run_repository.acquire_thread_lock(thread_id, run_id)
        started = time.perf_counter()
        with log_context(thread_id=thread_id, run_id=run_id):
            return self._locked_run(thread_id, user_id, invocation_state, config, safety, answers, run_id, started)

    def _locked_run(self, thread_id: str, user_id: str, invocation_state: dict[str, Any], config: RunnableConfig | None, safety: str, answers: dict[str, str], run_id: str, started: float) -> EventAgentState:
        run_created = False
        try:
            self.run_repository.create(thread_id, run_id)
            run_created = True

            invocation_config = dict(config or {})
            configurable = dict(invocation_config.get("configurable", {}))
            configurable["thread_id"] = thread_id
            invocation_config["configurable"] = configurable
            invocation_config["callbacks"] = [*(invocation_config.get("callbacks") or []), NodeLogger()]
            graph = self.graph if self.graph is not None else get_agent_graph()
            snapshot = graph.get_state(invocation_config)
            pending = [i for task in snapshot.tasks for i in task.interrupts]
            waiting = bool(pending)
            # while paused, the subgraph holds the steps taken so far: only this turn's steps go on this run's record
            known = {**snapshot.values, **self._paused_state(graph, invocation_config)} if waiting else snapshot.values
            earlier = len(known.get("node_trace") or [])

            content = invocation_state.get("user_request") or ""
            questions = self._asked(pending)
            if answers and not waiting:
                raise AnswerError("This conversation is not waiting for answers: send a message.", waiting=False)
            # a decision names the plan version it is about: one for an earlier version is refused, and nothing changes
            current = self._asked_approval(pending)
            for value in answers.values():
                decided = _DECISION.match(value)
                if decided and decided["approval"] != current:
                    raise AnswerError("That decision is for an earlier version of the plan, or was already made.", waiting=False)
            unknown = sorted(set(answers) - {q["id"] for q in questions})
            if unknown:
                raise AnswerError(f"These were not asked: {', '.join(unknown)}.", waiting=True)
            if waiting and not (content or answers):
                raise ValueError("This thread is waiting for an answer: send it as user_request or answers.")
            if content or answers:
                self.message_repository.create(thread_id, self._readable(content, answers, questions), "user")

            payload: Any = Command(resume={"message": content, "answers": answers, "turn": run_id}) if waiting else invocation_state
            with use_turn(run_id, renew=lambda: self.run_repository.acquire_thread_lock(thread_id, run_id)):
                result = graph.invoke(payload, config=invocation_config)

            interrupts = result.get("__interrupt__")
            if interrupts:
                result = {**result, **self._paused_state(graph, invocation_config), "status": paused_status(interrupts)}
            if safety:
                result = {**result, "privacy_notice": safety}
            if result.get("status"):
                reply = build_reply(thread_id, result)
                self.message_repository.create(thread_id, reply.reply, "assistant", {"status": reply.status})
            # while paused, the checkpoint (not the returned value) holds everything the subgraph has done so far
            self.run_repository.update(
                run_id,
                "waiting" if interrupts else "completed",
                node_trace=(result.get("node_trace") or [])[earlier:],
                usage=result.get("usage", {}),
            )
            if result.get("event_id"):
                self.thread_service.repository.set_event(thread_id, result["event_id"])
            self.thread_service.repository.touch(thread_id)
            log_event(log, "turn", duration_ms=round((time.perf_counter() - started) * 1000), outcome=result.get("status") or "in_progress", steps=len(result.get("node_trace") or []) - earlier, resumed=waiting)
            return result
        except AnswerError:
            log_event(log, "turn", level=logging.INFO, duration_ms=round((time.perf_counter() - started) * 1000), outcome="answers_refused")
            # nothing was run: the caller sent answers that do not fit
            if run_created:
                self.run_repository.update(run_id, "failed", error="answers did not fit the questions")
            raise
        except Exception as exc:
            log_event(log, "turn", level=logging.ERROR, duration_ms=round((time.perf_counter() - started) * 1000), outcome="failed", error=type(exc).__name__)
            if run_created:
                self.run_repository.update(run_id, "failed", error=f"{type(exc).__name__}: {str(exc)[:500]}")
            raise
        finally:
            self.run_repository.release_thread_lock(thread_id, run_id)


agent_service = AgentService()
