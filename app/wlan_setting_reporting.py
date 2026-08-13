from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill


HEADERS = [
    "Test Time",
    "Device ID",
    "Router IP",
    "SSID",
    "Before Channel",
    "Target Channel",
    "After Channel",
    "Band 5G",
    "Channel Width 5G",
    "Radio Power 5G",
    "2G Channel",
    "Apply Response",
    "Side Effect Check",
    "Final Result",
    "Failure Reason",
    "Run Folder",
]


def save_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def append_wlan_report(base: Path, row: dict) -> Path:
    report_dir = base / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"WLAN_Setting_Report_{datetime.now():%Y%m%d}.xlsx"

    if path.exists():
        wb = load_workbook(path)
        ws = wb.active
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "WLAN Setting"
        ws.append(HEADERS)
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="D9EAF7")
            cell.alignment = Alignment(horizontal="center")

    ws.append([row.get(header, "") for header in HEADERS])

    for column in ws.columns:
        width = max(
            12,
            min(
                42,
                max(len(str(cell.value or "")) for cell in column) + 2,
            ),
        )
        ws.column_dimensions[column[0].column_letter].width = width

    wb.save(path)
    return path
