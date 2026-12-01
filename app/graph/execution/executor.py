"""The steps of an approved plan: the event, then its sessions in order.

What each step stands at is read from the agent's write records, so it is the same after a failed turn or a restart. The write
tools decide whether anything is sent.
"""

from app.graph.review.approvals import ApprovalRequiredError
from app.persistence.write_repository import WriteRepository
from app.schemas.execution import ExecutionStep, StepFailure
from app.schemas.plan import EventPlan
from app.tools.custom.backend import BackendError
from app.utils.idempotency import event_key, session_key

# nothing the user can do in this conversation changes these
FINAL = frozenset({"NOT_APPROVED", "OUTCOME_UNKNOWN", "NO_CATEGORY", "NO_ORGANIZER"})
# said instead of the technical message
_SAID = {
    "UNAUTHORIZED": "Your sign-in was not accepted. Sign in again, then try again.",
    "TIMEOUT": "The LGPSM server did not answer in time.",
    "UNAVAILABLE": "The LGPSM server could not be reached or had a problem.",
    "BAD_RESPONSE": "The LGPSM server's reply could not be understood.",
    "RATE_LIMITED": "The LGPSM server is receiving too many requests. Wait a moment before trying again.",
}


def failure_of(error: ApprovalRequiredError | BackendError) -> StepFailure:
    if isinstance(error, ApprovalRequiredError):
        return StepFailure(code="NOT_APPROVED", message=str(error), final=True)
    return StepFailure(
        code=error.code, message=_SAID.get(error.code, error.message), retryable=error.retryable,
        may_have_happened=error.may_have_happened, final=error.code in FINAL,
    )


def steps_of(
    plan: EventPlan, approval_id: str, records: WriteRepository, failed: tuple[int | None, StepFailure] | None = None
) -> tuple[ExecutionStep, ...]:
    """Every step of the plan. `failed` is the step that just failed (None for the event, else the session's place) and why."""
    wanted = [(None, f"Event '{plan.title}'", event_key(approval_id))]
    wanted += [(i, f"Session '{s.title}'", session_key(approval_id, i)) for i, s in enumerate(plan.sessions)]
    steps = []
    for index, label, key in wanted:
        record = records.get(key) or {}
        recorded = record.get("status")
        if recorded == "done":
            status = "done"
        elif failed and failed[0] == index:
            status = "unknown" if failed[1].may_have_happened else "failed"
        else:
            status = {"started": "unknown", "refused": "failed"}.get(recorded, "pending")
        steps.append(ExecutionStep(
            kind="EVENT" if index is None else "SESSION", index=index, label=label, key=key, status=status,
            attempts=record.get("attempts", 0), result_id=record.get("result_id"),
        ))
    return tuple(steps)
