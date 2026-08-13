import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from openpyxl import Workbook, load_workbook

HEADERS=[
    "Inspection Time","Router IP","Scanned Device ID","Password DB File","Password Lookup Result","DB Record Status","Web S/N Match Result",
    "Web Model","Web Serial Number","Web LAN MAC","Web SSID","Web WPA Key Hash",
    "Label Model","Label Serial Number","Label MAC","Label SSID","Label WPA Key Hash",
    "Label GPON SN","Expected GPON SN","Other IDs",
    "Model Result","SN Result","MAC Result","SSID Result","WPA Key Result","GPON SN Result",
    "Overall Result","Original Overall Result","Final Overall Result",
    "Input Source","WAN Profile","WAN Expected Count","WAN Actual Count","WAN Default Result",
    "Original WAN Default Result","Final WAN Default Result","Final WAN Expected Count","Final WAN Actual Count",
    "WAN Error Count","WAN Warning Count","WAN Detail",
    "Original WAN Error Count","Original WAN Warning Count","Original WAN Detail","Final WAN Detail",
    "Retest","FQC Session ID","Final Sync Time","Run Folder"
]

def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12] if value else ""

def save_evidence(run_dir: Path,status,label,rows,wan_check=None):
    payload={"web":status.to_dict(),"label":label.to_dict(),"comparison":[r.to_dict() for r in rows],"wan_default_check":wan_check.to_dict() if wan_check else {}}
    (run_dir/'result.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')

def _ensure_headers(ws):
    # Use explicit cell access instead of ws[1] so legacy workbooks upgraded
    # during the same openpyxl session immediately expose newly appended columns.
    max_col=max(1,ws.max_column)
    headers=[ws.cell(1,col).value for col in range(1,max_col+1)]
    for h in HEADERS:
        if h not in headers:
            col=len(headers)+1
            ws.cell(1,col,h)
            headers.append(h)
    return headers


def _set_row_by_headers(ws,row_idx,data):
    headers=_ensure_headers(ws)
    index={h:i+1 for i,h in enumerate(headers) if h}
    for h,value in data.items():
        col=index.get(h)
        if col is None:
            col=len(headers)+1
            ws.cell(1,col,h)
            headers.append(h)
            index[h]=col
        ws.cell(row_idx,col,value)


def _parse_counts(actual: str):
    text=str(actual or "")
    em=re.search(r"Expected\s*=\s*(\d+)",text,re.I)
    am=re.search(r"Actual\s*=\s*(\d+)",text,re.I)
    return (int(em.group(1)) if em else None, int(am.group(1)) if am else None)


def append_excel(base: Path,router_ip: str,status,label,rows,overall: str,run_dir: Path,wan_check=None,credential_meta=None)->Path:
    path=base/f"Router_Label_Verification_{datetime.now():%Y%m%d}.xlsx"
    if path.exists():
        wb=load_workbook(path)
        ws=wb['Inspection_Result']
        _ensure_headers(ws)
    else:
        wb=Workbook()
        ws=wb.active
        ws.title='Inspection_Result'
        ws.append(HEADERS)

    result_map={r.field:r.result for r in rows}
    expected_gpon=next((r.web_raw for r in rows if r.field=='GPON SN'),'')
    wan_result=(wan_check.result if wan_check else 'REVIEW')
    wan_expected=(wan_check.expected_count if wan_check else 0)
    wan_actual=(wan_check.actual_count if wan_check else 0)
    data={
        "Inspection Time":datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        "Router IP":router_ip,
        "Scanned Device ID":(credential_meta or {}).get('scanned_device_id',''),
        "Password DB File":(credential_meta or {}).get('database_file',''),
        "Password Lookup Result":(credential_meta or {}).get('lookup_result',''),
        "DB Record Status":(credential_meta or {}).get('record_status',''),
        "Web S/N Match Result":(credential_meta or {}).get('web_sn_match',''),
        "Web Model":status.system.get('Device Name',''),
        "Web Serial Number":status.system.get('Serial Number',''),
        "Web LAN MAC":status.lan.get('MAC Address',''),
        "Web SSID":status.wireless.get('SSID',''),
        "Web WPA Key Hash":_hash(status.wireless.get('WPA Key','')),
        "Label Model":label.model,
        "Label Serial Number":label.serial_number,
        "Label MAC":label.mac_address,
        "Label SSID":label.ssid,
        "Label WPA Key Hash":_hash(label.wifi_password),
        "Label GPON SN":label.gpon_sn,
        "Expected GPON SN":expected_gpon,
        "Other IDs":' | '.join(label.other_ids),
        "Model Result":result_map.get('Model',''),
        "SN Result":result_map.get('Serial Number',''),
        "MAC Result":result_map.get('LAN MAC',''),
        "SSID Result":result_map.get('SSID',''),
        "WPA Key Result":result_map.get('WPA Key',''),
        "GPON SN Result":result_map.get('GPON SN',''),
        "Overall Result":overall,
        "Original Overall Result":overall,
        "Final Overall Result":overall,
        "Input Source":label.source,
        "WAN Profile":(wan_check.profile_name if wan_check else ''),
        "WAN Expected Count":wan_expected,
        "WAN Actual Count":wan_actual,
        "WAN Default Result":wan_result,
        "Original WAN Default Result":wan_result,
        "Final WAN Default Result":wan_result,
        "Final WAN Expected Count":wan_expected,
        "Final WAN Actual Count":wan_actual,
        "WAN Error Count":(wan_check.error_count if wan_check else 0),
        "WAN Warning Count":(wan_check.warning_count if wan_check else 0),
        "WAN Detail":(wan_check.detail_text() if wan_check else ''),
        "Original WAN Error Count":(wan_check.error_count if wan_check else 0),
        "Original WAN Warning Count":(wan_check.warning_count if wan_check else 0),
        "Original WAN Detail":(wan_check.detail_text() if wan_check else ''),
        "Final WAN Detail":(wan_check.detail_text() if wan_check else ''),
        "Retest":"NO",
        "FQC Session ID":"",
        "Final Sync Time":"",
        "Run Folder":str(run_dir),
    }
    row=ws.max_row+1
    _set_row_by_headers(ws,row,data)
    ws.freeze_panes='A2'
    ws.auto_filter.ref=ws.dimensions
    wb.save(path)
    return path


def sync_label_verification_final(base: Path,session)->Path|None:
    """Synchronize a Verification snapshot with the final FQC result.

    Legacy workbook safety:
    read original values from the pre-upgrade header layout first, then append
    new Final/Original columns and write them. This avoids touching newly-added
    blank cells before they are populated.
    """
    candidates=sorted(Path(base).glob("Router_Label_Verification_*.xlsx"),reverse=True)
    if not candidates:
        return None

    target_run=str(getattr(session,"verification_run_dir","") or "")
    target_sn=str(getattr(session,"device_id","") or "").strip().upper()
    c05=session.steps.get("C05_WAN_DEFAULT")
    final_wan=(c05.status if c05 else "")
    expected,actual=_parse_counts(c05.actual if c05 else "")
    retest="YES" if any(len(x.attempts)>1 for x in session.steps.values()) else "NO"

    for path in candidates:
        try:
            wb=load_workbook(path)
            if "Inspection_Result" not in wb.sheetnames:
                continue
            ws=wb["Inspection_Result"]

            # Capture old layout BEFORE header upgrade.
            old_headers=[ws.cell(1,c).value for c in range(1,ws.max_column+1)]
            old_idx={h:i+1 for i,h in enumerate(old_headers) if h}

            matches=[]
            for r in range(2,ws.max_row+1):
                run=str(ws.cell(r,old_idx["Run Folder"]).value or "") if "Run Folder" in old_idx else ""
                sn=str(ws.cell(r,old_idx["Scanned Device ID"]).value or "").strip().upper() if "Scanned Device ID" in old_idx else ""
                if target_run and run==target_run:
                    matches=[r]
                    break
                if target_sn and sn==target_sn:
                    matches.append(r)
            if not matches:
                continue

            row=matches[-1]
            original_overall=""
            if "Original Overall Result" in old_idx:
                original_overall=ws.cell(row,old_idx["Original Overall Result"]).value or ""
            if not original_overall and "Overall Result" in old_idx:
                original_overall=ws.cell(row,old_idx["Overall Result"]).value or ""

            original_wan=""
            if "Original WAN Default Result" in old_idx:
                original_wan=ws.cell(row,old_idx["Original WAN Default Result"]).value or ""
            if not original_wan and "WAN Default Result" in old_idx:
                original_wan=ws.cell(row,old_idx["WAN Default Result"]).value or ""

            original_error=0
            if "Original WAN Error Count" in old_idx:
                original_error=ws.cell(row,old_idx["Original WAN Error Count"]).value or 0
            elif "WAN Error Count" in old_idx:
                original_error=ws.cell(row,old_idx["WAN Error Count"]).value or 0

            original_warning=0
            if "Original WAN Warning Count" in old_idx:
                original_warning=ws.cell(row,old_idx["Original WAN Warning Count"]).value or 0
            elif "WAN Warning Count" in old_idx:
                original_warning=ws.cell(row,old_idx["WAN Warning Count"]).value or 0

            original_detail=""
            if "Original WAN Detail" in old_idx:
                original_detail=ws.cell(row,old_idx["Original WAN Detail"]).value or ""
            elif "WAN Detail" in old_idx:
                original_detail=ws.cell(row,old_idx["WAN Detail"]).value or ""

            data={
                "Original Overall Result":original_overall,
                "Final Overall Result":session.overall(),
                "Overall Result":session.overall(),
                "Original WAN Default Result":original_wan,
                "Final WAN Default Result":final_wan,
                "WAN Default Result":final_wan,
                "Original WAN Error Count":original_error,
                "Original WAN Warning Count":original_warning,
                "Original WAN Detail":original_detail,
                "Final WAN Detail":(c05.reason if c05 else ""),
                "WAN Detail":(c05.reason if c05 else ""),
                "Retest":retest,
                "FQC Session ID":session.session_id,
                "Final Sync Time":datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            if expected is not None:
                data["Final WAN Expected Count"]=expected
                data["WAN Expected Count"]=expected
            if actual is not None:
                data["Final WAN Actual Count"]=actual
                data["WAN Actual Count"]=actual
            if final_wan=="PASS":
                data["WAN Error Count"]=0
                data["WAN Warning Count"]=0

            _set_row_by_headers(ws,row,data)
            ws.freeze_panes='A2'
            ws.auto_filter.ref=ws.dimensions
            wb.save(path)
            return path
        except Exception:
            continue
    return None
