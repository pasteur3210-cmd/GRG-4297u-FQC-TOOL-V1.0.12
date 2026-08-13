from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
from openpyxl import load_workbook


HEX_RE = re.compile(r"^[0-9A-F]{12}$")
SERIAL_RE = re.compile(r"^(.*?)(\d+)$")


@dataclass
class IdentityCheck:
    enabled: bool = False
    sn_value: str = ""
    sn_range: str = "SKIP"
    mac_value: str = ""
    mac_range: str = "SKIP"
    mac_step: str = "SKIP"
    sn_duplicate_count: int = 0
    mac_duplicate_count: int = 0
    profile_error: str = ""

    @property
    def blocking_result(self) -> str:
        if not self.enabled:
            return "SKIP"
        if self.profile_error:
            return "FAIL"
        if "FAIL" in (self.sn_range, self.mac_range, self.mac_step):
            return "FAIL"
        if self.sn_range == "PASS" and self.mac_range == "PASS" and self.mac_step == "PASS":
            return "PASS"
        return "PENDING"

    def to_dict(self) -> dict[str, Any]:
        data=asdict(self)
        data["blocking_result"]=self.blocking_result
        return data


def normalize_mac(value: str) -> str:
    return re.sub(r"[^0-9A-Fa-f]", "", value or "").upper()


def display_mac(value: str) -> str:
    raw=normalize_mac(value)
    if len(raw)!=12:
        return value or ""
    return ":".join(raw[i:i+2] for i in range(0,12,2))


def mac_to_int(value: str) -> int:
    raw=normalize_mac(value)
    if not HEX_RE.fullmatch(raw):
        raise ValueError(f"MAC 格式錯誤：{value!r}")
    return int(raw,16)


def split_serial(value: str) -> tuple[str,int,int]:
    clean=(value or "").strip().upper()
    m=SERIAL_RE.fullmatch(clean)
    if not m:
        raise ValueError(f"S/N 必須以數字序號結尾：{value!r}")
    prefix,number=m.groups()
    return prefix,int(number),len(number)


def validate_profile(profile: dict[str,Any]) -> list[str]:
    if not profile.get("enabled",False):
        return []
    errors=[]
    sn_start=str(profile.get("sn_start","")).strip().upper()
    sn_end=str(profile.get("sn_end","")).strip().upper()
    mac_start=str(profile.get("mac_start","")).strip()
    mac_end=str(profile.get("mac_end","")).strip()
    try:
        p1,n1,w1=split_serial(sn_start)
        p2,n2,w2=split_serial(sn_end)
        if p1!=p2:
            errors.append("S/N Start / End Prefix 不一致")
        if w1!=w2:
            errors.append("S/N Start / End 數字碼數不一致")
        if n1>n2:
            errors.append("S/N Start 大於 S/N End")
    except ValueError as exc:
        errors.append(str(exc))
    try:
        m1=mac_to_int(mac_start); m2=mac_to_int(mac_end)
        if m1>m2:
            errors.append("MAC Start 大於 MAC End")
    except ValueError as exc:
        errors.append(str(exc))
    try:
        step=int(profile.get("mac_step",1))
        if step<=0:
            errors.append("MAC Step 必須大於 0")
    except Exception:
        errors.append("MAC Step 必須是正整數")
    return errors


def check_sn_range(value: str, profile: dict[str,Any]) -> tuple[str,str]:
    if not profile.get("enabled",False):
        return "SKIP","Identity Guard disabled"
    errors=validate_profile(profile)
    if errors:
        return "FAIL","Profile Error: "+"; ".join(errors)
    try:
        prefix,num,width=split_serial(value)
        p1,n1,w1=split_serial(str(profile["sn_start"]))
        p2,n2,w2=split_serial(str(profile["sn_end"]))
    except Exception as exc:
        return "FAIL",str(exc)
    if prefix!=p1 or prefix!=p2:
        return "FAIL",f"S/N Prefix 不符：Actual={prefix}, Expected={p1}"
    if width!=w1 or width!=w2:
        return "FAIL",f"S/N 數字碼數不符：Actual={width}, Expected={w1}"
    if not (n1<=num<=n2):
        return "FAIL",f"S/N OUT OF RANGE：{profile['sn_start']} ~ {profile['sn_end']}"
    return "PASS",f"S/N RANGE PASS：{profile['sn_start']} ~ {profile['sn_end']}"


def check_mac(value: str, profile: dict[str,Any]) -> tuple[str,str,str,str]:
    """Return normalized display MAC, range result, step result, reason."""
    if not profile.get("enabled",False):
        return display_mac(value),"SKIP","SKIP","Identity Guard disabled"
    errors=validate_profile(profile)
    if errors:
        return display_mac(value),"FAIL","FAIL","Profile Error: "+"; ".join(errors)
    try:
        current=mac_to_int(value)
        start=mac_to_int(str(profile["mac_start"]))
        end=mac_to_int(str(profile["mac_end"]))
        step=int(profile.get("mac_step",1))
    except Exception as exc:
        return display_mac(value),"FAIL","FAIL",str(exc)
    range_result="PASS" if start<=current<=end else "FAIL"
    step_result="PASS" if range_result=="PASS" and (current-start)%step==0 else "FAIL"
    reason=(
        f"MAC={display_mac(value)} Range={display_mac(str(profile['mac_start']))}~"
        f"{display_mac(str(profile['mac_end']))} Step={step} "
        f"Offset={current-start if current>=start else current-start}"
    )
    return display_mac(value),range_result,step_result,reason


def history_path(base: Path) -> Path:
    report_dir=Path(base)/"reports"
    report_dir.mkdir(parents=True,exist_ok=True)
    return report_dir/"Identity_History.jsonl"


def load_history(base: Path) -> list[dict[str,Any]]:
    path=history_path(base)
    if not path.exists():
        return []
    rows=[]
    for line in path.read_text(encoding="utf-8",errors="ignore").splitlines():
        try:
            item=json.loads(line)
            if isinstance(item,dict):
                rows.append(item)
        except Exception:
            continue
    return rows


def duplicate_counts(base: Path, sn: str="", mac: str="", exclude_session_id: str="") -> tuple[int,int]:
    """Count previous occurrences for INFO only.

    Primary source is Identity_History.jsonl. Legacy Label Verification reports
    are also scanned so units tested before V1.0.12 can still be listed.
    Verification Run Folder is used to avoid double-counting V1.0.12 sessions.
    """
    base=Path(base)
    sn=(sn or "").strip().upper()
    mac=normalize_mac(mac)
    sn_count=0; mac_count=0
    known_runs=set()

    for item in load_history(base):
        if exclude_session_id and item.get("session_id")==exclude_session_id:
            continue
        run=str(item.get("verification_run_dir","") or "")
        if run:
            known_runs.add(run)
        if sn and str(item.get("sn","")).strip().upper()==sn:
            sn_count+=1
        if mac and normalize_mac(str(item.get("mac","")))==mac:
            mac_count+=1

    # Legacy bootstrap from Router_Label_Verification reports.
    for path in sorted(base.glob("Router_Label_Verification_*.xlsx")):
        try:
            wb=load_workbook(path,data_only=True,read_only=True)
            if "Inspection_Result" not in wb.sheetnames:
                continue
            ws=wb["Inspection_Result"]
            headers=[c.value for c in next(ws.iter_rows(min_row=1,max_row=1))]
            idx={h:i for i,h in enumerate(headers) if h}
            for row in ws.iter_rows(min_row=2,values_only=True):
                run=str(row[idx["Run Folder"]] or "") if "Run Folder" in idx else ""
                if run and run in known_runs:
                    continue
                row_sn=str(row[idx["Scanned Device ID"]] or "").strip().upper() if "Scanned Device ID" in idx else ""
                row_mac=normalize_mac(str(row[idx["Web LAN MAC"]] or "")) if "Web LAN MAC" in idx else ""
                if sn and row_sn==sn:
                    sn_count+=1
                if mac and row_mac==mac:
                    mac_count+=1
            wb.close()
        except Exception:
            continue
    return sn_count,mac_count


def record_history(base: Path, session) -> Path:
    path=history_path(base)
    existing={str(x.get("session_id","")) for x in load_history(base)}
    if session.session_id in existing:
        return path
    guard=getattr(session,"identity_guard",{}) or {}
    row={
        "session_id":session.session_id,
        "sn":session.device_id,
        "mac":guard.get("mac_value",""),
        "overall":session.overall(),
        "session_status":session.session_status,
        "sn_range":guard.get("sn_range",""),
        "mac_range":guard.get("mac_range",""),
        "mac_step":guard.get("mac_step",""),
        "time":(session.end_time.isoformat() if session.end_time else ""),
        "report_path":getattr(session,"report_path",""),
        "verification_run_dir":getattr(session,"verification_run_dir",""),
    }
    with path.open("a",encoding="utf-8") as f:
        f.write(json.dumps(row,ensure_ascii=False)+"\n")
    return path
