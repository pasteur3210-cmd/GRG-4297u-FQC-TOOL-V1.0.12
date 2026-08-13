from __future__ import annotations
from datetime import datetime
from pathlib import Path
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from .fqc_session import STEP_ORDER, STEP_LABELS

SUMMARY_HEADERS=["Session ID","S/N","Model",
                 "Identity Guard","S/N Range","MAC","MAC Range","MAC Step",
                 "S/N Duplicate Count","MAC Duplicate Count",
                 *[STEP_LABELS[s] for s in STEP_ORDER],
                 "Overall","Original Overall","Retest","Session Status","Start Time","End Time",
                 "Last Updated","Cycle Time (sec)","Run Folder"]

def _style_header(sheet):
    for cell in sheet[1]:
        cell.font=Font(bold=True); cell.fill=PatternFill("solid",fgColor="D9EAF7")
        cell.alignment=Alignment(horizontal="center")

def _ensure_sheet(wb,name,headers):
    if name in wb.sheetnames:
        ws=wb[name]
        existing=[c.value for c in ws[1]]
        for h in headers:
            if h not in existing:
                ws.cell(1,len(existing)+1,h); existing.append(h)
        return ws
    ws=wb.create_sheet(name); ws.append(headers); _style_header(ws); return ws

def _find_session_row(ws,session_id):
    headers=[c.value for c in ws[1]]
    if "Session ID" not in headers: return None
    col=headers.index("Session ID")+1
    for row in range(2,ws.max_row+1):
        if ws.cell(row,col).value==session_id: return row
    return None

def _original_overall(session):
    guard=getattr(session,"identity_guard",{}) or {}
    if guard.get("enabled",False) and guard.get("blocking_result")=="FAIL":
        return "FAIL"
    initial=[]
    for sid in STEP_ORDER:
        attempts=session.steps[sid].attempts
        initial.append(attempts[0]["result"] if attempts else session.steps[sid].status)
    if any(x=="ERROR" for x in initial): return "ERROR"
    if any(x=="FAIL" for x in initial): return "FAIL"
    if any(x=="REVIEW" for x in initial): return "REVIEW"
    if all(x in {"PASS","SKIPPED","RETEST_PASS"} for x in initial): return "PASS"
    return "TESTING"

def sync_fqc_report(base:Path,session,path:Path|None=None)->Path:
    report_dir=base/"reports"; report_dir.mkdir(parents=True,exist_ok=True)
    path=Path(path) if path else report_dir/f"FQC_Final_Report_{datetime.now():%Y%m%d}.xlsx"
    if path.exists():
        wb=load_workbook(path)
        ws=wb["Summary"] if "Summary" in wb.sheetnames else wb.active
    else:
        wb=Workbook(); ws=wb.active; ws.title="Summary"; ws.append(SUMMARY_HEADERS); _style_header(ws)

    # Backward-compatible Summary header upgrade.
    headers=[c.value for c in ws[1]]
    for h in SUMMARY_HEADERS:
        if h not in headers:
            ws.cell(1,len(headers)+1,h); headers.append(h)

    detail=_ensure_sheet(wb,"Detail",["Session ID","S/N","Step ID","Test Item","Status","Completed",
                                      "Actual","Reason","Start Time","End Time","Evidence","Attempt Count"])
    history=_ensure_sheet(wb,"Attempt History",["Session ID","S/N","Step ID","Test Item","Attempt","Kind",
                                                "Result","Time","Actual","Reason","Evidence"])
    identity=_ensure_sheet(wb,"Identity Guard",[
        "Session ID","S/N","Enabled","S/N Range","S/N Reason","MAC","MAC Range","MAC Step","MAC Reason",
        "S/N Duplicate Count","MAC Duplicate Count","Blocking Result","Profile"
    ])

    end=session.end_time or datetime.now()
    cycle=int((end-session.start_time).total_seconds())
    retest=any(len(session.steps[s].attempts)>1 for s in STEP_ORDER)
    guard=getattr(session,"identity_guard",{}) or {}
    row_map={"Session ID":session.session_id,"S/N":session.device_id,"Model":session.model,
             "Identity Guard":guard.get("blocking_result","SKIP"),
             "S/N Range":guard.get("sn_range","SKIP"),
             "MAC":guard.get("mac_value",""),
             "MAC Range":guard.get("mac_range","SKIP"),
             "MAC Step":guard.get("mac_step","SKIP"),
             "S/N Duplicate Count":guard.get("sn_duplicate_count",0),
             "MAC Duplicate Count":guard.get("mac_duplicate_count",0),
             **{STEP_LABELS[s]:session.steps[s].status for s in STEP_ORDER},
             "Overall":session.overall(),"Original Overall":_original_overall(session),
             "Retest":"YES" if retest else "NO","Session Status":session.session_status,
             "Start Time":session.start_time.strftime("%Y-%m-%d %H:%M:%S"),
             "End Time":end.strftime("%Y-%m-%d %H:%M:%S"),
             "Last Updated":session.last_update_time or end.strftime("%Y-%m-%d %H:%M:%S"),
             "Cycle Time (sec)":cycle,"Run Folder":str(session.run_dir)}
    headers=[c.value for c in ws[1]]
    row=_find_session_row(ws,session.session_id)
    if row is None:
        row=ws.max_row+1
    for col,h in enumerate(headers,1):
        ws.cell(row,col,row_map.get(h,""))

    # Detail is a current-state view: replace rows for this session.
    dheaders=[c.value for c in detail[1]]
    rows_to_delete=[]
    sid_col=dheaders.index("Session ID")+1
    for r in range(2,detail.max_row+1):
        if detail.cell(r,sid_col).value==session.session_id: rows_to_delete.append(r)
    for r in reversed(rows_to_delete): detail.delete_rows(r)
    for sid in STEP_ORDER:
        x=session.steps[sid]
        m={"Session ID":session.session_id,"S/N":session.device_id,"Step ID":sid,"Test Item":x.label,
           "Status":x.status,"Completed":x.completed,"Actual":x.actual,"Reason":x.reason,
           "Start Time":x.start_time,"End Time":x.end_time,"Evidence":x.evidence,
           "Attempt Count":len(x.attempts)}
        detail.append([m.get(h,"") for h in dheaders])

    # Attempt History is immutable/de-duplicated by Session + Step + Attempt.
    hheaders=[c.value for c in history[1]]
    existing=set()
    if history.max_row>=2:
        idx={h:i+1 for i,h in enumerate(hheaders)}
        for r in range(2,history.max_row+1):
            existing.add((history.cell(r,idx["Session ID"]).value,
                          history.cell(r,idx["Step ID"]).value,
                          history.cell(r,idx["Attempt"]).value))
    for sid in STEP_ORDER:
        x=session.steps[sid]
        for a in x.attempts:
            key=(session.session_id,sid,a["attempt"])
            if key in existing: continue
            m={"Session ID":session.session_id,"S/N":session.device_id,"Step ID":sid,"Test Item":x.label,
               "Attempt":a["attempt"],"Kind":a["kind"],"Result":a["result"],"Time":a["time"],
               "Actual":a["actual"],"Reason":a["reason"],"Evidence":a["evidence"]}
            history.append([m.get(h,"") for h in hheaders]); existing.add(key)

    # Identity Guard is a current-state view: one row per Session.
    iheaders=[c.value for c in identity[1]]
    if identity.max_row>=2:
        sid_col=iheaders.index("Session ID")+1
        rows=[r for r in range(2,identity.max_row+1) if identity.cell(r,sid_col).value==session.session_id]
        for r in reversed(rows):
            identity.delete_rows(r)
    guard=getattr(session,"identity_guard",{}) or {}
    imap={
        "Session ID":session.session_id,
        "S/N":session.device_id,
        "Enabled":"YES" if guard.get("enabled",False) else "NO",
        "S/N Range":guard.get("sn_range","SKIP"),
        "S/N Reason":guard.get("sn_reason",""),
        "MAC":guard.get("mac_value",""),
        "MAC Range":guard.get("mac_range","SKIP"),
        "MAC Step":guard.get("mac_step","SKIP"),
        "MAC Reason":guard.get("mac_reason",""),
        "S/N Duplicate Count":guard.get("sn_duplicate_count",0),
        "MAC Duplicate Count":guard.get("mac_duplicate_count",0),
        "Blocking Result":guard.get("blocking_result","SKIP"),
        "Profile":str(guard.get("profile",{})),
    }
    identity.append([imap.get(h,"") for h in iheaders])

    for sheet in (ws,detail,history,identity):
        for column in sheet.columns:
            width=max(12,min(42,max(len(str(c.value or "")) for c in column)+2))
            sheet.column_dimensions[column[0].column_letter].width=width

    wb.save(path); return path

def append_fqc_report(base:Path,session)->Path:
    return sync_fqc_report(base,session)

def update_fqc_report_after_retest(base:Path,session)->Path:
    target=Path(session.report_path) if session.report_path else None
    return sync_fqc_report(base,session,target)
