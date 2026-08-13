from __future__ import annotations
from dataclasses import dataclass, field

LOCKABLE_FIELDS = ("serial_number", "mac_address", "ssid", "wifi_password", "gpon_sn")

@dataclass
class FieldLock:
    state: str = "WAIT"
    candidate: str = ""
    confirmations: int = 0
    locked_value: str = ""

@dataclass
class SmartLockEngine:
    required_confirmations: int = 2
    fields: dict[str, FieldLock] = field(
        default_factory=lambda: {name: FieldLock() for name in LOCKABLE_FIELDS}
    )

    def reset(self) -> None:
        self.fields = {name: FieldLock() for name in LOCKABLE_FIELDS}

    def is_locked(self, name: str) -> bool:
        return self.fields[name].state == "LOCK"

    def offer(self, name: str, value: str, passes: bool) -> bool:
        item = self.fields[name]
        if item.state == "LOCK" or not value:
            return item.state == "LOCK"
        if not passes:
            item.state = "WAIT"
            item.candidate = ""
            item.confirmations = 0
            return False
        if value == item.candidate:
            item.confirmations += 1
        else:
            item.candidate = value
            item.confirmations = 1
        item.state = "VERIFY"
        if item.confirmations >= self.required_confirmations:
            item.state = "LOCK"
            item.locked_value = value
            return True
        return False

    def status(self, name: str) -> str:
        item = self.fields[name]
        if item.state == "VERIFY":
            return f"VERIFY {item.confirmations}/{self.required_confirmations}"
        return item.state

    def all_locked(self) -> bool:
        return all(self.is_locked(name) for name in LOCKABLE_FIELDS)
