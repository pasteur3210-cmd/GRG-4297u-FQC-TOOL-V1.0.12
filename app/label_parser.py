import re
from .models import LabelData
from .normalizer import format_mac
from .scanner_input import classify_value, parse_wifi_qr

MAC_RE = re.compile(r"(?i)(?:[0-9A-F]{2}[:-]){5}[0-9A-F]{2}|\b[0-9A-F]{12}\b")
MODEL_PATTERNS = [re.compile(r"(?i)\bGRG[-_ ]?4297U\b")]
SN_PATTERNS = [
    re.compile(r"(?i)(?:S/?N|SERIAL(?:\s+NUMBER)?)\s*[:：#-]?\s*([A-Z0-9_-]{6,32})"),
    re.compile(r"(?i)\b([A-Z0-9]{4,12}-[A-Z0-9_-]{4,24})\b"),
]

def parse_label_text(text: str, barcodes: list[str] | None = None, source: str = "camera/ocr") -> LabelData:
    codes = [x.strip() for x in (barcodes or []) if x and x.strip()]
    joined = "\n".join(codes + ([text] if text else []))
    model = ""; serial = ""; mac = ""; gpon_sn = ""; other_ids: list[str] = []; ssid = ""; wifi_password = ""

    # Structured scanner/barcode values get priority over OCR.
    for code in codes:
        category = classify_value(code)
        if category == "WIFI_QR":
            wifi = parse_wifi_qr(code); ssid = ssid or wifi.get("ssid", ""); wifi_password = wifi_password or wifi.get("wifi_password", "")
        elif category == "MODEL" and not model:
            m = MODEL_PATTERNS[0].search(code); model = m.group(0).replace("_", "-").replace(" ", "-") if m else code
        elif category == "MAC" and not mac:
            mac = format_mac(code)
        elif category == "GPON_SN" and not gpon_sn:
            gpon_sn = re.sub(r"[^0-9A-Fa-f]", "", code).upper()
        elif category == "SERIAL" and not serial:
            serial = code
        elif category in {"OTHER_ID", "UNKNOWN"}:
            other_ids.append(code)

    if not model:
        for pattern in MODEL_PATTERNS:
            match = pattern.search(joined)
            if match: model = match.group(0).replace("_", "-").replace(" ", "-"); break
    if not mac:
        match = MAC_RE.search(joined)
        if match: mac = format_mac(match.group(0))
    if not serial:
        for pattern in SN_PATTERNS:
            match = pattern.search(joined)
            if match: serial = match.group(1); break

    return LabelData(model=model, serial_number=serial, mac_address=mac, gpon_sn=gpon_sn, other_ids=other_ids,
                     ssid=ssid, wifi_password=wifi_password, raw_text=joined, source=source)
