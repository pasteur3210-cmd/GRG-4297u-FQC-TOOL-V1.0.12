from __future__ import annotations

import hmac
from .models import LabelData, ComparisonRow
from .normalizer import normalize_mac, normalize_model, normalize_serial

GPON_PREFIX = "434D5444"

def normalize_gpon_sn(value: str) -> str:
    import re
    compact = re.sub(r"[^0-9A-Fa-f]", "", value or "").upper()
    return compact if len(compact) == 16 and all(c in "0123456789ABCDEF" for c in compact) else ""

def expected_gpon_sn_from_mac(mac: str) -> str:
    normalized = normalize_mac(mac)
    if not normalized:
        return ""
    return GPON_PREFIX + normalized.replace(":", "")[-8:]

def _compare(field: str, web: str, label: str, normalizer) -> ComparisonRow:
    wn, ln = normalizer(web), normalizer(label)
    if not wn or not ln:
        return ComparisonRow(field, web, label, wn, ln, "REVIEW", "Web或標籤資料缺失/格式無效")
    if wn == ln:
        return ComparisonRow(field, web, label, wn, ln, "PASS", "正規化後完全一致")
    return ComparisonRow(field, web, label, wn, ln, "FAIL", "正規化後內容不同")

def _monitor_model(web: str, label: str) -> ComparisonRow:
    wn, ln = normalize_model(web), normalize_model(label)
    if not wn or not ln:
        return ComparisonRow("Model", web, label, wn, ln, "REVIEW", "Web Model或固定Label Model缺失/格式無效")
    if wn == ln:
        return ComparisonRow("Model", web, label, wn, ln, "PASS", "固定Label Model與Web Model完全一致")
    return ComparisonRow("Model", web, label, wn, ln, "FAIL", "固定Label Model與Web Model不同")

def _compare_gpon_sn(web_mac: str, label_gpon_sn: str) -> ComparisonRow:
    expected = expected_gpon_sn_from_mac(web_mac)
    actual = normalize_gpon_sn(label_gpon_sn)
    if not expected:
        return ComparisonRow("GPON SN", "", label_gpon_sn, expected, actual, "REVIEW", "Web LAN MAC缺失或格式無效，無法推算GPON SN")
    if not actual:
        return ComparisonRow("GPON SN", expected, label_gpon_sn, expected, actual, "REVIEW", "標籤GPON SN缺失或格式無效")
    if actual == expected:
        return ComparisonRow("GPON SN", expected, label_gpon_sn, expected, actual, "PASS", "符合固定規則：434D5444 + LAN MAC後8碼")
    return ComparisonRow("GPON SN", expected, label_gpon_sn, expected, actual, "FAIL", "GPON SN與固定演算法推算值不同")

def _compare_ssid(web: str, label: str) -> ComparisonRow:
    # SSID is case-sensitive and internal spaces/symbols are significant.
    wn, ln = (web or "").strip(), (label or "").strip()
    if not wn or not ln:
        return ComparisonRow("SSID", web, label, wn, ln, "REVIEW", "Web或標籤SSID缺失")
    if wn == ln:
        return ComparisonRow("SSID", web, label, wn, ln, "PASS", "SSID完全一致（大小寫敏感）")
    return ComparisonRow("SSID", web, label, wn, ln, "FAIL", "SSID內容不同")

def _compare_wpa_key(web: str, label: str) -> ComparisonRow:
    if not web or not label:
        return ComparisonRow("WPA Key", web, label, "", "", "REVIEW", "Web或標籤WPA Key缺失")
    if hmac.compare_digest(web.encode("utf-8"), label.encode("utf-8")):
        return ComparisonRow("WPA Key", web, label, "", "", "PASS", "WPA Key完全一致（安全比較）")
    return ComparisonRow("WPA Key", web, label, "", "", "FAIL", "WPA Key內容不同")

def compare_device(status, label: LabelData) -> list[ComparisonRow]:
    web_mac = status.lan.get("MAC Address", "")
    return [
        _monitor_model(status.system.get("Device Name", ""), label.model),
        _compare("Serial Number", status.system.get("Serial Number", ""), label.serial_number, normalize_serial),
        _compare("LAN MAC", web_mac, label.mac_address, normalize_mac),
        _compare_ssid(status.wireless.get("SSID", ""), label.ssid),
        _compare_wpa_key(status.wireless.get("WPA Key", ""), label.wifi_password),
        _compare_gpon_sn(web_mac, label.gpon_sn),
    ]

def overall_result(rows: list[ComparisonRow]) -> str:
    if any(row.result == "FAIL" for row in rows): return "FAIL"
    if any(row.result == "REVIEW" for row in rows): return "REVIEW"
    if any(row.result == "WARN" for row in rows): return "WARN"
    return "PASS"
