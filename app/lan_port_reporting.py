from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill


HEADERS = [
    "Test Time", "Device ID", "Router IP", "Port",
    "Expected Speed", "Actual Link", "Actual Speed", "Duplex",
    "Warmup Sent", "Warmup Received", "Warmup Lost",
    "Attempt 1 Sent", "Attempt 1 Received", "Attempt 1 Lost", "Attempt 1 Loss %",
    "Attempt 2 Sent", "Attempt 2 Received", "Attempt 2 Lost", "Attempt 2 Loss %",
    "Final Result", "Failure Reason", "Run Folder",
]


def save_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def append_lan_report(base: Path, rows: list[dict]) -> Path:
    report_dir = base / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"LAN_Port_Check_Report_{datetime.now():%Y%m%d}.xlsx"

    if path.exists():
        wb = load_workbook(path)
        ws = wb.active
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "LAN Port Check"
        ws.append(HEADERS)
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="D9EAF7")
            cell.alignment = Alignment(horizontal="center")

    for row in rows:
        ws.append([row.get(header, "") for header in HEADERS])

    for column in ws.columns:
        width = max(12, min(42, max(len(str(cell.value or "")) for cell in column) + 2))
        ws.column_dimensions[column[0].column_letter].width = width
    wb.save(path)
    return path
