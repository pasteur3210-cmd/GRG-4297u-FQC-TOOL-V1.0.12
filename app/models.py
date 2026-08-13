from dataclasses import dataclass, asdict, field
from typing import Any

@dataclass
class LabelData:
    model: str = ""
    serial_number: str = ""
    mac_address: str = ""
    gpon_sn: str = ""
    other_ids: list[str] = field(default_factory=list)
    ssid: str = ""
    wifi_password: str = ""
    raw_text: str = ""
    source: str = "manual"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if payload.get("wifi_password"):
            payload["wifi_password"] = "********"
        return payload

@dataclass
class ComparisonRow:
    field: str
    web_raw: str
    label_raw: str
    web_normalized: str
    label_normalized: str
    result: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.field == "WPA Key":
            payload["web_raw"] = "********" if self.web_raw else ""
            payload["label_raw"] = "********" if self.label_raw else ""
            payload["web_normalized"] = ""
            payload["label_normalized"] = ""
        return payload
