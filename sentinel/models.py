from dataclasses import dataclass, field
from enum import Enum
import time, uuid

class Status(Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    PARTIAL = "PARTIAL"
    NOT_TESTED = "NOT_TESTED"

@dataclass
class Evidence:
    verification_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    component: str = ""
    test_case: str = ""
    expected: str = ""
    actual: str = ""
    command: str = ""
    exit_code: int | None = None
    environment: str = ""
    started: float = field(default_factory=time.time)
    ended: float | None = None
    artifacts: list[str] = field(default_factory=list)
    status: Status = Status.NOT_TESTED
