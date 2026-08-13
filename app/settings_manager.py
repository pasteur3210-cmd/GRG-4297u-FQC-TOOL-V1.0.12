from __future__ import annotations
import json
from pathlib import Path
from typing import Any


DEFAULT_SETTINGS = {
    "sn_validation": {
        "mode": "fixed_length",
        "enabled": True,
        "expected_length": 18,
        "allowed_pattern": r"^[A-Z0-9-]+$",
    },
    "password_database": {
        "last_path": "",
        "auto_login_after_scan": True,
        "worksheet": "",
    },
    "pon_status": {
        "tx_power_lower": "",
        "tx_power_upper": "",
    },
    "identity_guard": {
        "enabled": False,
        "sn_start": "",
        "sn_end": "",
        "mac_start": "",
        "mac_end": "",
        "mac_step": 1,
    },
    "lan_port_check": {
        "ping_ip": "192.168.1.1",
        "warmup_count": 5,
        "formal_count": 50,
        "timeout": 5,
        "allowed_loss": 0,
        "link_stable_count": 3,
        "poll_interval": 2.0,
        "retest_delay": 2.0,
        "cable_change_timeout": 120,
        "connection_retry_delay": 1.0,
        "connection_retry_max_delay": 5.0
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class SettingsManager:
    def __init__(self, path: Path):
        self.path = path
        self.data = DEFAULT_SETTINGS
        self.load()

    def load(self) -> dict[str, Any]:
        try:
            if self.path.exists():
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                self.data = deep_merge(DEFAULT_SETTINGS, loaded)
            else:
                self.data = json.loads(json.dumps(DEFAULT_SETTINGS))
        except Exception:
            self.data = json.loads(json.dumps(DEFAULT_SETTINGS))
        return self.data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
