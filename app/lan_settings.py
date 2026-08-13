from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any
import ipaddress


@dataclass(frozen=True)
class LanRuntimeSettings:
    ping_ip: str = "192.168.1.1"
    warmup_count: int = 5
    formal_count: int = 50
    timeout: int = 5
    allowed_loss: int = 0
    link_stable_count: int = 3
    poll_interval: float = 2.0
    retest_delay: float = 2.0
    cable_change_timeout: int = 120
    connection_retry_delay: float = 1.0
    connection_retry_max_delay: float = 5.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_LAN_SETTINGS = LanRuntimeSettings().to_dict()
REQUIRED_LAN_SETTING_KEYS = frozenset(DEFAULT_LAN_SETTINGS)


def migrate_lan_settings(saved: Any) -> tuple[dict[str, Any], list[str]]:
    source = saved if isinstance(saved, dict) else {}
    migrated = dict(source)
    added: list[str] = []
    for key, value in DEFAULT_LAN_SETTINGS.items():
        if key not in migrated:
            migrated[key] = value
            added.append(key)
    return migrated, added


def build_lan_runtime_settings(
    saved: Any,
    gui_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    merged, _ = migrate_lan_settings(saved)
    if gui_values:
        merged.update(gui_values)

    try:
        values = {
            "ping_ip": str(merged["ping_ip"]).strip(),
            "warmup_count": int(merged["warmup_count"]),
            "formal_count": int(merged["formal_count"]),
            "timeout": int(merged["timeout"]),
            "allowed_loss": int(merged["allowed_loss"]),
            "link_stable_count": int(merged["link_stable_count"]),
            "poll_interval": float(merged["poll_interval"]),
            "retest_delay": float(merged["retest_delay"]),
            "cable_change_timeout": int(merged["cable_change_timeout"]),
            "connection_retry_delay": float(merged["connection_retry_delay"]),
            "connection_retry_max_delay": float(merged["connection_retry_max_delay"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"LAN Port Check 設定格式錯誤：{exc}") from exc

    try:
        ipaddress.ip_address(values["ping_ip"])
    except ValueError as exc:
        raise ValueError(f"Ping IP 格式錯誤：{values['ping_ip']}") from exc

    positive_ints = (
        "warmup_count",
        "formal_count",
        "timeout",
        "link_stable_count",
        "cable_change_timeout",
    )
    for key in positive_ints:
        if values[key] <= 0:
            raise ValueError(f"{key} 必須大於 0")

    if values["allowed_loss"] < 0:
        raise ValueError("allowed_loss 不可小於 0")
    if values["allowed_loss"] >= values["formal_count"]:
        raise ValueError("allowed_loss 必須小於 formal_count")

    positive_floats = (
        "poll_interval",
        "retest_delay",
        "connection_retry_delay",
        "connection_retry_max_delay",
    )
    for key in positive_floats:
        if values[key] <= 0:
            raise ValueError(f"{key} 必須大於 0")

    if values["connection_retry_max_delay"] < values["connection_retry_delay"]:
        raise ValueError(
            "connection_retry_max_delay 不可小於 connection_retry_delay"
        )

    missing = REQUIRED_LAN_SETTING_KEYS - values.keys()
    if missing:
        raise ValueError("LAN設定缺失：" + ", ".join(sorted(missing)))
    return values
