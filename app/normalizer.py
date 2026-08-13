import re

def normalize_model(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())

def normalize_serial(value: str) -> str:
    value = re.sub(r"(?i)^\s*(S/?N|SERIAL(?:\s+NUMBER)?)\s*[:：#-]?\s*", "", value or "")
    return re.sub(r"\s+", "", value).upper()

def normalize_mac(value: str) -> str:
    compact = re.sub(r"[^0-9A-Fa-f]", "", value or "").upper()
    return compact if len(compact) == 12 else ""

def format_mac(value: str) -> str:
    compact = normalize_mac(value)
    return ":".join(compact[i:i+2] for i in range(0, 12, 2)) if compact else value
