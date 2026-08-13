from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime


@dataclass
class AutomationResult:
    operation_state: str = "IDLE"
    result: str = "WAIT"
    reason: str = ""
    actual: str = ""
    evidence: str = ""
    started_at: str = ""
    ended_at: str = ""
    already_target: bool = False
    applied: bool = False

    def start(self, state: str):
        self.operation_state = state
        self.started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return self

    def finish(self, state: str, result: str, reason: str = "", actual: str = "", evidence: str = ""):
        self.operation_state = state
        self.result = result
        self.reason = reason
        self.actual = actual
        self.evidence = evidence
        self.ended_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return self

    def to_dict(self):
        return asdict(self)
