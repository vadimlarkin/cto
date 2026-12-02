"""Model-free gate and receipt recovery for a CTO worker adapter."""

from dataclasses import dataclass
from enum import Enum


class UsageSource(str, Enum):
    WORKER_TELEMETRY = "worker_telemetry"
    SHARED_SUBSCRIPTION = "shared_subscription"
    ESTIMATE = "estimate"
    UNAVAILABLE = "unavailable"
    NO_MODEL_CALL = "no_model_call"


@dataclass(frozen=True)
class Attempt:
    attempt_id: str
    actual_model: str | None
    status: str
    usage_source: UsageSource
    usage: dict[str, int] | None = None


def launch(attempt_id, repository, operations, *, probe, save, run):
    """Call the effective worker's nonmutating dispatcher probes before model entry.

    The worker supplies probe, save and run. Probe returns True only for
    confirmed permission. The worker's run returns its observed receipt, even
    for model failures. A durable start record remains if completion is unknown.
    """
    try:
        if not operations:
            raise ValueError("required operations must be specified")
        for operation in operations:
            if probe(repository, operation) is not True:
                raise PermissionError(operation)
    except Exception:
        receipt = Attempt(attempt_id, None, "preflight_blocked", UsageSource.NO_MODEL_CALL)
        save(receipt)
        return receipt

    save(Attempt(attempt_id, None, "starting", UsageSource.UNAVAILABLE))
    receipt = run(attempt_id)
    if receipt.attempt_id != attempt_id:
        raise ValueError("worker returned a different attempt ID")
    save(receipt)
    return receipt


def submit_once(assignment_key, *, submit, read):
    """Look up the stable key before sending and after a lost acknowledgement.

    The outbound channel must enforce idempotency for this key across concurrent
    callers. A timed-out submit gets one read and never a second write here.
    """
    existing = read(assignment_key)
    if existing is not None:
        return existing
    try:
        return submit(assignment_key)
    except TimeoutError:
        existing = read(assignment_key)
        if existing is None:
            raise
        return existing


def record_acceptance(origin, receipt, *, allowed_origin, publish):
    """Send only to the independently authorized origin selected by the owner."""
    if not origin or origin != allowed_origin:
        raise PermissionError("origin is outside the authorized return channel")
    publish(origin, receipt)
