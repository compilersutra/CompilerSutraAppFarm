from dataclasses import dataclass, field
import uuid

STATUS = {"OPEN","CONFIRMED","FIXED","REGRESSION","WONT_FIX"}

@dataclass
class Defect:
    defect_id: str = field(default_factory=lambda: f"DEF-{uuid.uuid4().hex[:8]}")
    component: str = ""
    severity: str = "medium"
    title: str = ""
    description: str = ""
    reproduction: str = ""
    expected: str = ""
    actual: str = ""
    evidence: list[str] = field(default_factory=list)
    first_run: str = ""
    last_run: str = ""
    status: str = "OPEN"
    root_cause: str = ""

def validate_status(s):
    if s not in STATUS:
        raise ValueError(s)
