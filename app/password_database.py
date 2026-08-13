from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import hashlib
import re

from openpyxl import load_workbook


REQUIRED_COLUMNS = ("Device ID", "Admin Password")


@dataclass
class PasswordRecord:
    device_id: str
    admin_password: str
    status: str = ""
    row_number: int = 0


@dataclass
class DatabaseLoadResult:
    path: str = ""
    worksheet: str = ""
    total_rows: int = 0
    valid_rows: int = 0
    unique_ids: int = 0
    duplicate_ids: list[str] = field(default_factory=list)
    missing_password_ids: list[str] = field(default_factory=list)
    invalid_status_ids: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.errors


@dataclass
class LookupResult:
    result: str
    reason_code: str
    message: str
    device_id: str
    password: str = ""
    password_length: int = 0
    password_hash_prefix: str = ""
    row_number: int = 0
    record_status: str = ""


def normalize_device_id(value: str) -> str:
    return (value or "").strip().upper()


def password_fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8] if value else ""


def validate_serial(value: str, enabled: bool = True, expected_length: int = 17,
                    allowed_pattern: str = r"^[A-Z0-9-]+$") -> tuple[bool, str, str]:
    cleaned = normalize_device_id(value)
    if not cleaned:
        return False, cleaned, "S/N 不可空白"
    if enabled and len(cleaned) != int(expected_length):
        return False, cleaned, f"S/N 長度錯誤：預期 {expected_length}，實際 {len(cleaned)}"
    if allowed_pattern and not re.fullmatch(allowed_pattern, cleaned):
        return False, cleaned, "S/N 含有不允許的字元"
    return True, cleaned, "PASS"


class PasswordDatabase:
    def __init__(self) -> None:
        self.path: Path | None = None
        self.worksheet = ""
        self.index: dict[str, list[PasswordRecord]] = {}
        self.load_result = DatabaseLoadResult()

    def clear(self) -> None:
        self.path = None
        self.worksheet = ""
        self.index = {}
        self.load_result = DatabaseLoadResult()

    def load(self, path: str | Path, worksheet: str = "") -> DatabaseLoadResult:
        self.clear()
        target = Path(path)
        result = DatabaseLoadResult(path=str(target))
        if not target.exists():
            result.errors.append("Password Database 檔案不存在")
            self.load_result = result
            return result

        try:
            wb = load_workbook(target, read_only=True, data_only=True)
        except Exception as exc:
            result.errors.append(f"無法開啟 Password Database：{exc}")
            self.load_result = result
            return result

        try:
            ws = wb[worksheet] if worksheet and worksheet in wb.sheetnames else wb[wb.sheetnames[0]]
            result.worksheet = ws.title
            header_cells = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
            headers = [str(x).strip() if x is not None else "" for x in header_cells]
            mapping = {name: idx for idx, name in enumerate(headers)}
            missing = [name for name in REQUIRED_COLUMNS if name not in mapping]
            if missing:
                result.errors.append("缺少必要欄位：" + ", ".join(missing))
                self.load_result = result
                return result

            status_idx = mapping.get("Status")
            for row_number, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                result.total_rows += 1
                raw_id = row[mapping["Device ID"]] if mapping["Device ID"] < len(row) else None
                raw_pw = row[mapping["Admin Password"]] if mapping["Admin Password"] < len(row) else None
                raw_status = row[status_idx] if status_idx is not None and status_idx < len(row) else ""
                device_id = normalize_device_id("" if raw_id is None else str(raw_id))
                password = "" if raw_pw is None else str(raw_pw)
                status = "" if raw_status is None else str(raw_status).strip()
                if not device_id:
                    continue
                record = PasswordRecord(device_id, password, status, row_number)
                self.index.setdefault(device_id, []).append(record)
                result.valid_rows += 1
                if not password:
                    result.missing_password_ids.append(device_id)
                if status and status.upper() not in {"OK", "PASS", "SUCCESS"}:
                    result.invalid_status_ids.append(device_id)

            result.unique_ids = len(self.index)
            result.duplicate_ids = sorted(k for k, values in self.index.items() if len(values) > 1)
            self.path = target
            self.worksheet = result.worksheet
            self.load_result = result
            return result
        finally:
            wb.close()

    def lookup(self, device_id: str) -> LookupResult:
        normalized = normalize_device_id(device_id)
        if not self.load_result.ready or self.path is None:
            return LookupResult("FAIL", "PASSWORD_DB_NOT_LOADED", "Password Database 尚未載入", normalized)
        records = self.index.get(normalized, [])
        if not records:
            return LookupResult("FAIL", "DEVICE_ID_NOT_FOUND", "S/N 不存在於 Password Database", normalized)
        if len(records) > 1:
            return LookupResult("FAIL", "DEVICE_ID_DUPLICATE", "S/N 在 Password Database 中有重複資料", normalized)
        record = records[0]
        if not record.admin_password:
            return LookupResult("FAIL", "ADMIN_PASSWORD_MISSING", "Admin Password 空白", normalized,
                                row_number=record.row_number, record_status=record.status)
        if record.status and record.status.upper() not in {"OK", "PASS", "SUCCESS"}:
            return LookupResult("FAIL", "RECORD_STATUS_NOT_OK",
                                f"資料列 Status 不允許使用：{record.status}", normalized,
                                row_number=record.row_number, record_status=record.status)
        return LookupResult(
            "PASS", "PASSWORD_LOOKUP_SUCCESS", "Password lookup success", normalized,
            password=record.admin_password,
            password_length=len(record.admin_password),
            password_hash_prefix=password_fingerprint(record.admin_password),
            row_number=record.row_number,
            record_status=record.status,
        )
