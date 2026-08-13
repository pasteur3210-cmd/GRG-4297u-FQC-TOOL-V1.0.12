from __future__ import annotations

import re
import time
from dataclasses import dataclass
from .normalizer import format_mac

MAC12_RE = re.compile(r"(?i)^[0-9A-F]{12}$")
WIFI_RE = re.compile(r"^WIFI:(.*)$", re.IGNORECASE | re.DOTALL)
MODEL_RE = re.compile(r"(?i)\bGRG[-_ ]?4297U\b")
GPON_SN_RE = re.compile(r"(?i)^434D5444[0-9A-F]{8}$")

@dataclass
class ScannerRecord:
    raw_value: str
    scanned_at: float
    category: str
    duplicate: bool = False

class ScannerSession:
    def __init__(self, duplicate_window_seconds: float = 2.0):
        self.duplicate_window_seconds = duplicate_window_seconds
        self.records: list[ScannerRecord] = []
        self._last_seen: dict[str, float] = {}

    def clear(self) -> None:
        self.records.clear(); self._last_seen.clear()

    def add(self, raw: str) -> ScannerRecord | None:
        value = (raw or "").strip().replace("\x00", "")
        if not value:
            return None
        now = time.time(); key = value.upper()
        duplicate = key in self._last_seen and now - self._last_seen[key] <= self.duplicate_window_seconds
        self._last_seen[key] = now
        rec = ScannerRecord(value, now, classify_value(value), duplicate)
        self.records.append(rec)
        return rec


def classify_value(value: str) -> str:
    v = value.strip()
    if WIFI_RE.match(v): return "WIFI_QR"
    if MODEL_RE.search(v): return "MODEL"
    compact = re.sub(r"[^0-9A-Fa-f]", "", v)
    if GPON_SN_RE.fullmatch(compact): return "GPON_SN"
    if MAC12_RE.fullmatch(compact): return "MAC"
    if re.fullmatch(r"(?i)[A-Z0-9]{4,12}-[A-Z0-9_-]{4,24}", v): return "SERIAL"
    if re.fullmatch(r"(?i)[A-Z0-9]{12,32}", v): return "OTHER_ID"
    return "UNKNOWN"


def parse_wifi_qr(value: str) -> dict[str, str]:
    if not WIFI_RE.match(value.strip()): return {}
    body = value.strip()[5:]
    result: dict[str, str] = {}
    # Common WIFI:T:WPA;S:ssid;P:password;H:false;; format.
    for part in body.split(";"):
        if ":" not in part: continue
        key, val = part.split(":", 1)
        key = key.strip().upper()
        if key == "S": result["ssid"] = val
        elif key == "P": result["wifi_password"] = val
        elif key == "T": result["encryption"] = val
        elif key == "H": result["hidden"] = val
    return result


def records_to_values(records: list[ScannerRecord]) -> list[str]:
    return [r.raw_value for r in records if not r.duplicate]
