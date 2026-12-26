from enum import Enum

class State(Enum):
    PLANNED = "PLANNED"
    READY = "READY"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"

VALID = {
    State.PLANNED: {State.READY, State.BLOCKED},
    State.READY: {State.RUNNING, State.BLOCKED},
    State.RUNNING: {State.COMPLETED, State.FAILED, State.BLOCKED},
}

def transition(current, nxt):
    if nxt not in VALID.get(current, set()):
        raise ValueError(f"invalid transition {current}->{nxt}")
    return nxt
