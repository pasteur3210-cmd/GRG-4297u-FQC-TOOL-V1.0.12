from __future__ import annotations

from dataclasses import dataclass, asdict, field
import json
from pathlib import Path
from typing import Any


@dataclass
class WanIssue:
    interface: str
    field: str
    expected: str
    actual: str
    severity: str
    reason_code: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class WanCheckResult:
    profile_name: str = ""
    model: str = ""
    result: str = "REVIEW"
    reason: str = ""
    expected_count: int = 0
    actual_count: int = 0
    error_count: int = 0
    warning_count: int = 0
    issues: list[WanIssue] = field(default_factory=list)
    actual_entries: list[dict[str, str]] = field(default_factory=list)

    def detail_text(self) -> str:
        if not self.issues:
            return "All expected WAN entries matched"
        parts = []
        for issue in self.issues:
            parts.append(
                f"{issue.interface}.{issue.field} expected={issue.expected or '<missing>'} "
                f"actual={issue.actual or '<missing>'} [{issue.reason_code}]"
            )
        return "; ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_name": self.profile_name,
            "model": self.model,
            "result": self.result,
            "reason": self.reason,
            "expected_count": self.expected_count,
            "actual_count": self.actual_count,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "issues": [x.to_dict() for x in self.issues],
            "actual_entries": self.actual_entries,
        }


def load_profile(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def compare_wan_default(actual_entries: list[dict[str, str]], profile: dict[str, Any]) -> WanCheckResult:
    result = WanCheckResult(
        profile_name=str(profile.get("profile_name", "")),
        model=str(profile.get("model", "")),
        expected_count=len(profile.get("expected_entries", [])),
        actual_count=len(actual_entries),
        actual_entries=actual_entries,
    )
    if not actual_entries:
        result.result = "REVIEW"
        result.reason = "WAN table missing or empty"
        return result

    expected = {str(x["interface"]): x for x in profile.get("expected_entries", [])}
    actual = {str(x.get("interface", "")): x for x in actual_entries}
    fields = profile.get("comparison_fields", ["interface", "vlan_id", "connection_type", "protocol"])

    for interface, expected_entry in expected.items():
        actual_entry = actual.get(interface)
        if actual_entry is None:
            result.issues.append(WanIssue(
                interface, "interface", interface, "", "FAIL", "FAIL_WAN_INTERFACE_MISSING"
            ))
            continue
        for field in fields:
            if field == "interface":
                continue
            exp = str(expected_entry.get(field, "")).strip()
            act = str(actual_entry.get(field, "")).strip()
            if exp != act:
                result.issues.append(WanIssue(
                    interface, field, exp, act, "FAIL", f"FAIL_WAN_{field.upper()}_MISMATCH"
                ))

    strict_extra = bool(profile.get("strict_unexpected_interface", False))
    for interface in sorted(set(actual) - set(expected)):
        result.issues.append(WanIssue(
            interface, "interface", "", interface,
            "FAIL" if strict_extra else "WARN",
            "FAIL_WAN_UNEXPECTED_INTERFACE" if strict_extra else "WARN_WAN_UNEXPECTED_INTERFACE",
        ))

    result.error_count = sum(x.severity == "FAIL" for x in result.issues)
    result.warning_count = sum(x.severity == "WARN" for x in result.issues)

    if result.error_count:
        result.result = "FAIL"
        result.reason = f"{result.error_count} WAN default mismatch(es)"
    elif result.warning_count:
        result.result = "WARN"
        result.reason = f"{result.warning_count} unexpected WAN interface(s)"
    else:
        result.result = "PASS"
        result.reason = "All expected WAN entries matched"
    return result
