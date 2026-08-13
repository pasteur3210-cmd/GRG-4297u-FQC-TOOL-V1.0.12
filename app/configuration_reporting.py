from __future__ import annotations
from pathlib import Path
from datetime import datetime
import json
from openpyxl import Workbook,load_workbook

def save_json(path:Path,data): path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
def append_config_report(base:Path,row:dict)->Path:
    path=base/f"WAN_Configuration_Report_{datetime.now():%Y%m%d}.xlsx"
    headers=['Time','Device ID','Router IP','Profile','Before Interface','Before Mode','Before VLAN','After Interface','After Mode','After VLAN','802.1p','Multicast VLAN','Apply Result','Verify Result','Overall','Run Folder']
    if path.exists(): wb=load_workbook(path); ws=wb.active
    else: wb=Workbook(); ws=wb.active; ws.title='WAN_Configuration'; ws.append(headers)
    row.setdefault('Time',datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    ws.append([row.get(h,'') for h in headers]); ws.freeze_panes='A2'; wb.save(path); return path
