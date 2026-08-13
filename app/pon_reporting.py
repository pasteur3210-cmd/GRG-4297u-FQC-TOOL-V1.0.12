from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment


HEADERS = [
    "Test Time", "Device ID", "Router IP",
    "Temperature", "Voltage", "Tx Power",
    "Tx Lower Limit", "Tx Upper Limit", "Tx Result", "Tx Detail",
    "Rx Power", "Bias Current", "ONU State",
    "OMCI Vendor ID", "OMCI Software Version 1", "OMCI Software Version 2",
    "OMCI Equipment ID", "HW Version", "OMCI Record Status",
    "Overall", "Run Folder",
]


def save_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def append_pon_report(base: Path, row: dict) -> Path:
    report_dir = base / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"PON_Status_Report_{datetime.now():%Y%m%d}.xlsx"

    if path.exists():
        wb = load_workbook(path)
        ws = wb.active
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "PON Status"
        ws.append(HEADERS)
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="D9EAF7")
            cell.alignment = Alignment(horizontal="center")

    ws.append([row.get(header, "") for header in HEADERS])
    for column in ws.columns:
        width = max(12, min(40, max(len(str(cell.value or "")) for cell in column) + 2))
        ws.column_dimensions[column[0].column_letter].width = width
    wb.save(path)
    return path
