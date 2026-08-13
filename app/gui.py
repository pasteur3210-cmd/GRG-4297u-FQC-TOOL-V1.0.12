from __future__ import annotations
import hashlib, sys, threading, traceback
from pathlib import Path
import cv2
import ttkbootstrap as tb
from ttkbootstrap.constants import *
from tkinter import messagebox, filedialog
from PIL import Image, ImageTk
from router_oqc.client import RouterClient
from .camera_manager import CameraManager
from .vision import decode_barcodes, ocr_frame
from .ocr_runtime import configure_tesseract
from .label_parser import parse_label_text
from .models import LabelData
from .comparison import compare_device, overall_result
from .logging_manager import RunLogger
from .reporting import append_excel, save_evidence
from .scanner_input import ScannerSession, records_to_values
from .smart_lock import SmartLockEngine
from .wan_default import load_profile, compare_wan_default, WanCheckResult
from .password_database import PasswordDatabase, validate_serial
from .settings_manager import SettingsManager
from .configuration_tab import ConfigurationTab
from .fqc_flow_tab import FQCFlowTab
from .notifications import auto_notice

APP_VERSION='1.0.12'
FIXED_LABEL_MODEL='GRG-4297u'
def base_dir(): return Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]
def resource_dir(): return Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[1]))
def key_fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8] if value else ""

class MainWindow:
    def __init__(self,root):
        self.root=root; root.title(f'FQC Production Test System V{APP_VERSION}'); root.geometry('1780x980')
        self.base=base_dir(); self.logs=RunLogger(self.base); self.status=None; self.raw_pages={}; self.label=LabelData(); self.rows=[]
        self.camera=CameraManager(); self.last_frame=None; self.preview_job=None; self.scanner=ScannerSession()
        self.locks=SmartLockEngine(required_confirmations=2); self.live_active=False; self.live_busy=False; self.live_job=None; self.auto_saved=False
        self.wan_check=WanCheckResult()
        self.wan_profile_path=resource_dir()/'config'/'wan_default_grg4297u.json'
        self.settings=SettingsManager(self.base/'config'/'runtime_settings.json')
        self.password_db=PasswordDatabase()
        self.lookup_meta={}; self.scanned_device_id=''; self.login_in_progress=False
        # Build Tk variables/widgets only after non-GUI services are initialized.
        self._build()
        self.scan_cameras(False)
        self.auto_load_password_database()
        root.protocol('WM_DELETE_WINDOW',self.close)
        self.logs.execution.info('APPLICATION_START version=%s',APP_VERSION)
        self.ocr_runtime=configure_tesseract(debug=self.logs.debug.debug)
        self.logs.execution.info('OCR_RUNTIME available=%s path=%s temp=%s',self.ocr_runtime.available,self.ocr_runtime.tesseract_path,self.ocr_runtime.temp_path)

    def _build(self):
        self.main_nb=tb.Notebook(self.root); self.main_nb.pack(fill=BOTH,expand=True)
        self.fqc_page=tb.Frame(self.main_nb)
        self.verify_page=tb.Frame(self.main_nb)
        self.config_page=tb.Frame(self.main_nb)
        self.main_nb.add(self.fqc_page,text='FQC Production Flow')
        self.main_nb.add(self.verify_page,text='Verification Tool')
        self.main_nb.add(self.config_page,text='Configuration Tool')
        outer=tb.Frame(self.verify_page,padding=8); outer.pack(fill=BOTH,expand=True)
        self.configuration_tab=ConfigurationTab(self.config_page,self.base,self.settings)
        left=tb.Labelframe(outer,text='1. Router Web GUI 資料擷取',padding=8); left.pack(side=LEFT,fill=Y,padx=(0,6))
        center=tb.Labelframe(outer,text='2. 底殼標籤擷取',padding=8); center.pack(side=LEFT,fill=BOTH,expand=True,padx=(0,6))
        right=tb.Labelframe(outer,text='3. 自動比對與欄位鎖定',padding=8); right.pack(side=LEFT,fill=BOTH,expand=True)

        keys=['ip','protocol','user','password','web_model','web_sn','web_mac','firmware','web_ssid','web_wpa',
              'label_model','label_sn','label_mac','label_ssid','label_wpa','label_gpon_sn','camera','wan_result','password_db_path','scan_sn','sn_length','sn_length_enabled','auto_login','password_db_status','sn_status']
        self.vars={k:tb.StringVar() for k in keys}
        self.vars['sn_length_enabled']=tb.BooleanVar(value=bool(self.settings.data['sn_validation']['enabled']))
        self.vars['auto_login']=tb.BooleanVar(value=bool(self.settings.data['password_database']['auto_login_after_scan']))
        self.vars['ip'].set('192.168.1.1'); self.vars['protocol'].set('https'); self.vars['user'].set('admin')
        self.vars['sn_length'].set(str(self.settings.data['sn_validation']['expected_length']))
        self.vars['password_db_path'].set(self.settings.data['password_database'].get('last_path',''))
        self.vars['label_model'].set(FIXED_LABEL_MODEL)


        r=0
        tb.Label(left,text='Password Database').grid(row=r,column=0,sticky=W,pady=4)
        db_row=tb.Frame(left); db_row.grid(row=r,column=1,sticky=EW,pady=4)
        tb.Entry(db_row,textvariable=self.vars['password_db_path']).pack(side=LEFT,fill=X,expand=True)
        tb.Button(db_row,text='選擇',command=self.select_password_database,width=6).pack(side=LEFT,padx=(4,0))
        r+=1
        self.db_state=tb.Label(left,text='DB：尚未載入')
        self.db_state.grid(row=r,column=0,columnspan=2,sticky=W,pady=2); r+=1

        tb.Label(left,text='待測物 S/N').grid(row=r,column=0,sticky=W,pady=4)
        sn_row=tb.Frame(left); sn_row.grid(row=r,column=1,sticky=EW,pady=4)
        self.sn_entry=tb.Entry(sn_row,textvariable=self.vars['scan_sn'],font=('Consolas',11))
        self.sn_entry.pack(side=LEFT,fill=X,expand=True)
        self.sn_entry.bind('<Return>',self.on_device_sn_enter)
        tb.Button(sn_row,text='查找/登入',command=self.process_scanned_sn,width=9).pack(side=LEFT,padx=(4,0))
        r+=1
        setting_row=tb.Frame(left); setting_row.grid(row=r,column=0,columnspan=2,sticky=EW,pady=2)
        tb.Checkbutton(setting_row,text='檢查 S/N 長度',variable=self.vars['sn_length_enabled'],
                       command=self.save_sn_settings).pack(side=LEFT)
        tb.Label(setting_row,text='預期碼數').pack(side=LEFT,padx=(8,2))
        length_entry=tb.Entry(setting_row,textvariable=self.vars['sn_length'],width=5)
        length_entry.pack(side=LEFT)
        length_entry.bind('<FocusOut>',lambda e:self.save_sn_settings())
        tb.Checkbutton(setting_row,text='刷入後自動登入',variable=self.vars['auto_login'],
                       command=self.save_sn_settings).pack(side=LEFT,padx=(8,0))
        r+=1
        self.sn_state=tb.Label(left,text='S/N 狀態：等待掃描')
        self.sn_state.grid(row=r,column=0,columnspan=2,sticky=W,pady=(2,6)); r+=1

        for label,key,show in [('Router IP','ip',''),('Protocol','protocol',''),('Username','user',''),('Password','password','*')]:
            tb.Label(left,text=label).grid(row=r,column=0,sticky=W,pady=4)
            tb.Entry(left,textvariable=self.vars[key],show=show).grid(row=r,column=1,sticky=EW,pady=4); r+=1
        left.columnconfigure(1,weight=1)
        tb.Button(left,text='登入並抓取全部 DUT 資料',command=self.fetch_web,bootstyle=PRIMARY).grid(row=r,column=0,columnspan=2,sticky=EW,pady=8); r+=1
        for label,key in [('Web Model','web_model'),('Web Serial Number','web_sn'),('Web LAN MAC','web_mac'),
                          ('Firmware','firmware'),('Web SSID','web_ssid'),('Web WPA Key','web_wpa'),('WAN Default','wan_result')]:
            tb.Label(left,text=label).grid(row=r,column=0,sticky=W,pady=4)
            tb.Entry(left,textvariable=self.vars[key],state='readonly',width=35).grid(row=r,column=1,sticky=EW,pady=4); r+=1
        self.web_state=tb.Label(left,text='尚未抓取'); self.web_state.grid(row=r,column=0,columnspan=2,sticky=W,pady=10)

        self.nb=tb.Notebook(center); self.nb.pack(fill=BOTH,expand=True)
        self.cam_tab=tb.Frame(self.nb,padding=5); self.scan_tab=tb.Frame(self.nb,padding=8); self.manual_tab=tb.Frame(self.nb,padding=8)
        self.nb.add(self.cam_tab,text='Camera 即時辨識'); self.nb.add(self.scan_tab,text='Barcode Scanner'); self.nb.add(self.manual_tab,text='手動輸入')
        top=tb.Frame(self.cam_tab); top.pack(fill=X)
        self.camera_combo=tb.Combobox(top,textvariable=self.vars['camera'],state='readonly',width=16); self.camera_combo.pack(side=LEFT,padx=(0,5))
        for text,cmd in [('重新掃描',self.scan_cameras),('啟動/停止 CAM',self.toggle_camera),('自動對焦',self.autofocus)]:
            tb.Button(top,text=text,command=cmd).pack(side=LEFT,padx=3)
        self.live_button=tb.Button(top,text='開始即時自動辨識',command=self.toggle_live,bootstyle=WARNING)
        self.live_button.pack(side=LEFT,padx=3)
        self.preview=tb.Label(self.cam_tab,text='Camera preview',anchor=CENTER); self.preview.pack(fill=BOTH,expand=True,pady=8)
        self.live_state=tb.Label(self.cam_tab,text='即時辨識：停止；PASS 欄位需連續確認 2 次後鎖定')
        self.live_state.pack(anchor=W)

        tb.Label(self.scan_tab,text='USB HID Barcode Scanner：每筆以 Enter 結束；掃描後立即解析與自動比對。').pack(anchor=W,pady=(0,8))
        scanbar=tb.Frame(self.scan_tab); scanbar.pack(fill=X)
        self.scanner_entry=tb.Entry(scanbar,font=('Consolas',14)); self.scanner_entry.pack(side=LEFT,fill=X,expand=True,padx=(0,5)); self.scanner_entry.bind('<Return>',self.on_scanner_enter)
        tb.Button(scanbar,text='開始掃描/鎖定焦點',bootstyle=PRIMARY,command=self.focus_scanner).pack(side=LEFT,padx=3)
        tb.Button(scanbar,text='清除掃描',command=self.clear_scanner).pack(side=LEFT,padx=3)
        self.scanner_state=tb.Label(self.scan_tab,text='Scanner 狀態：等待開始'); self.scanner_state.pack(anchor=W,pady=5)
        self.scanner_text=tb.Text(self.scan_tab,height=18,font=('Consolas',11)); self.scanner_text.pack(fill=BOTH,expand=True)

        tb.Label(self.manual_tab,text='Label Model 使用固定生產值 GRG-4297u；不依賴 Camera/OCR，並與 Web Model 正式比對。').pack(anchor=W)

        form=tb.Labelframe(center,text='解析後標籤資料（PASS 鎖定後不再被 Camera 覆蓋）',padding=6); form.pack(fill=X,pady=6)
        fields=[('Label Model','label_model',None),('Label Serial Number','label_sn','serial_number'),
                ('Label MAC','label_mac','mac_address'),('Label SSID','label_ssid','ssid'),
                ('Label WPA Key','label_wpa','wifi_password'),('Label GPON SN','label_gpon_sn','gpon_sn')]
        self.lock_labels={}
        for i,(label,key,lock_name) in enumerate(fields):
            tb.Label(form,text=label).grid(row=i,column=0,sticky=W,pady=3)
            show='*' if key=='label_wpa' else ''
            entry_state='readonly' if key=='label_model' else 'normal'
            tb.Entry(form,textvariable=self.vars[key],show=show,state=entry_state).grid(row=i,column=1,sticky=EW,pady=3)
            if key=='label_model':
                tb.Label(form,text='LOCK',width=12,bootstyle=SUCCESS).grid(row=i,column=2,sticky=W,padx=4)
            elif lock_name:
                lock_label=tb.Label(form,text='WAIT',width=12)
                lock_label.grid(row=i,column=2,sticky=W,padx=4)
                self.lock_labels[lock_name]=lock_label
        form.columnconfigure(1,weight=1)
        tb.Button(form,text='解除全部鎖定',command=self.unlock_all).grid(row=len(fields),column=0,columnspan=3,sticky=EW,pady=5)
        self.raw_text=tb.Text(center,height=6); self.raw_text.pack(fill=X)

        cols=('field','web','label','result','reason'); self.tree=tb.Treeview(right,columns=cols,show='headings',height=22)
        for c,t,w in [('field','項目',110),('web','Web/預期值',210),('label','底殼標籤',210),('result','結果',75),('reason','原因',280)]:
            self.tree.heading(c,text=t); self.tree.column(c,width=w,anchor=W)
        self.tree.pack(fill=BOTH,expand=True)
        self.overall_label=tb.Label(right,text='等待比對',font=('Microsoft JhengHei',20,'bold'),anchor=CENTER); self.overall_label.pack(fill=X,pady=5)
        tb.Button(right,text='立即執行比對',bootstyle=INFO,command=self.compare).pack(fill=X,pady=4)
        tb.Button(right,text='查看 WAN Default 明細',command=self.show_wan_details).pack(fill=X,pady=4)
        tb.Button(right,text='儲存 Excel 與證據',bootstyle=SUCCESS,command=self.save).pack(fill=X,pady=4)
        tb.Button(right,text='新一筆檢驗',command=self.new_record).pack(fill=X,pady=4)


        # FQC Production Flow is built last so it can share the already-created
        # Verification StringVars, Password DB and Configuration Tool services.
        self.fqc_flow_tab=FQCFlowTab(self.fqc_page,self)
        self.main_nb.select(self.fqc_page)

    def save_sn_settings(self):
        try:
            expected=max(1,int(self.vars['sn_length'].get().strip()))
        except Exception:
            expected=18
            self.vars['sn_length'].set('18')
        self.settings.data['sn_validation']['enabled']=bool(self.vars['sn_length_enabled'].get())
        self.settings.data['sn_validation']['expected_length']=expected
        self.settings.data['password_database']['auto_login_after_scan']=bool(self.vars['auto_login'].get())
        self.settings.data['password_database']['last_path']=self.vars['password_db_path'].get().strip()
        self.settings.save()

    def auto_load_password_database(self):
        path=self.vars['password_db_path'].get().strip()
        if path:
            self.load_password_database(path,show_message=False)
        self.sn_entry.focus_force()

    def select_password_database(self):
        path=filedialog.askopenfilename(
            title='選擇 S/N 與 Admin Password 對照表',
            filetypes=[('Excel files','*.xlsx *.xlsm'),('All files','*.*')]
        )
        if not path:
            return
        self.vars['password_db_path'].set(path)
        self.save_sn_settings()
        self.load_password_database(path,show_message=True)

    def load_password_database(self,path,show_message=True):
        self.logs.execution.info('PASSWORD_DB_LOAD_START path=%s',path)
        result=self.password_db.load(path,self.settings.data['password_database'].get('worksheet',''))
        if result.ready:
            text=(f"DB READY：Rows={result.total_rows}, Unique={result.unique_ids}, "
                  f"Duplicate={len(result.duplicate_ids)}, MissingPW={len(result.missing_password_ids)}")
            style=WARNING if result.duplicate_ids or result.missing_password_ids else SUCCESS
            self.db_state.configure(text=text,bootstyle=style)
            self.logs.execution.info(
                'PASSWORD_DB_LOAD_SUCCESS sheet=%s rows=%s unique=%s duplicate=%s missing_password=%s invalid_status=%s',
                result.worksheet,result.total_rows,result.unique_ids,len(result.duplicate_ids),
                len(result.missing_password_ids),len(result.invalid_status_ids)
            )
            self.logs.test.info('T601 Password Database File Available PASS')
            self.logs.test.info('T602 Required Columns Available PASS')
            self.logs.test.info('T603 Device ID Uniqueness RESULT=%s duplicate_count=%s',
                                'PASS' if not result.duplicate_ids else 'WARN',len(result.duplicate_ids))
            if show_message:
                messagebox.showinfo('Password Database',text)
        else:
            text='DB ERROR：'+'; '.join(result.errors)
            self.db_state.configure(text=text,bootstyle=DANGER)
            self.logs.debug.error('PASSWORD_DB_LOAD_FAIL errors=%s',result.errors)
            if show_message:
                messagebox.showerror('Password Database',text)

    def on_device_sn_enter(self,event=None):
        self.process_scanned_sn()
        return 'break'

    def clear_credentials(self):
        self.vars['password'].set('')
        self.lookup_meta={}
        self.scanned_device_id=''
        self.sn_state.configure(text='S/N 狀態：等待掃描',bootstyle=SECONDARY)

    def process_scanned_sn(self):
        if self.login_in_progress:
            return
        self.vars['password'].set('')
        raw=self.vars['scan_sn'].get()
        try:
            expected=int(self.vars['sn_length'].get().strip())
        except Exception:
            expected=18
            self.vars['sn_length'].set('18')
        enabled=bool(self.vars['sn_length_enabled'].get())
        pattern=self.settings.data['sn_validation'].get('allowed_pattern',r'^[A-Z0-9-]+$')
        valid,cleaned,message=validate_serial(raw,enabled,expected,pattern)
        self.vars['scan_sn'].set(cleaned)
        self.logs.execution.info('DEVICE_ID_SCAN_RECEIVED value=%s length=%s',cleaned,len(cleaned))
        self.logs.test.info('T611 S/N Length Check expected=%s actual=%s result=%s',
                            expected,len(cleaned),'PASS' if valid else 'FAIL')
        if not valid:
            self.sn_state.configure(text='S/N FAIL：'+message,bootstyle=DANGER)
            self.logs.execution.warning('DEVICE_ID_FORMAT_FAIL reason=%s',message)
            messagebox.showerror('S/N 格式錯誤',message)
            self.sn_entry.focus_force()
            self.sn_entry.selection_range(0,END)
            return

        lookup=self.password_db.lookup(cleaned)
        self.logs.test.info('T613 S/N Database Lookup result=%s reason=%s',
                            lookup.result,lookup.reason_code)
        if lookup.result!='PASS':
            self.sn_state.configure(text=f"S/N FAIL：{lookup.message}",bootstyle=DANGER)
            self.logs.execution.warning('PASSWORD_LOOKUP_FAIL device_id=%s reason=%s',
                                        cleaned,lookup.reason_code)
            messagebox.showerror('Password 查找失敗',lookup.message)
            self.sn_entry.focus_force()
            self.sn_entry.selection_range(0,END)
            return

        self.scanned_device_id=cleaned
        self.vars['password'].set(lookup.password)
        self.lookup_meta={
            'scanned_device_id':cleaned,
            'database_file':Path(self.password_db.path).name if self.password_db.path else '',
            'lookup_result':'PASS',
            'record_status':lookup.record_status,
            'web_sn_match':'PENDING',
        }
        self.sn_state.configure(
            text=f"S/N PASS／Password FOUND (Len={lookup.password_length}, Hash={lookup.password_hash_prefix})",
            bootstyle=SUCCESS
        )
        self.logs.execution.info(
            'PASSWORD_LOOKUP_SUCCESS device_id=%s row=%s password_length=%s password_hash=%s status=%s',
            cleaned,lookup.row_number,lookup.password_length,lookup.password_hash_prefix,lookup.record_status
        )
        self.logs.test.info('T614 Admin Password Available PASS length=%s hash=%s',
                            lookup.password_length,lookup.password_hash_prefix)
        if self.vars['auto_login'].get():
            self.fetch_web()

    def fetch_web(self):
        if self.login_in_progress:return
        if not self.vars['password'].get():
            messagebox.showwarning('登入','請先掃描 S/N 並取得 Password，或手動輸入 Password')
            return
        self.login_in_progress=True
        self.web_state.configure(text='抓取中...')
        threading.Thread(target=self._fetch_worker,daemon=True).start()

    def _fetch_worker(self):
        client=None
        try:
            ip=self.vars['ip'].get().strip()
            client=RouterClient(ip,protocol=self.vars['protocol'].get().strip(),timeout=12,verify_tls=False,debug=self.logs.debug.debug)
            self.logs.execution.info('WEB_FETCH_START ip=%s',ip)
            client.login(self.vars['user'].get(),self.vars['password'].get())
            self.status,self.raw_pages=client.fetch_all()
            for filename,html in self.raw_pages.items():
                (self.logs.run_dir/filename).write_text(html,encoding='utf-8',errors='replace')
            self.logs.execution.info(
                'WIRELESS_FETCH_SUCCESS ssid=%s key_length=%s key_hash=%s encryption=%s',
                self.status.wireless.get('SSID',''),
                self.status.wireless.get('WPA Key Length',''),
                self.status.wireless.get('WPA Key SHA256','')[:8],
                self.status.wireless.get('Encryption',''),
            )
            self.root.after(0,self._show_web)
        except Exception as exc:
            self.logs.debug.error('WEB_FETCH_FAIL %s\n%s',exc,traceback.format_exc())
            self.root.after(0,lambda:messagebox.showerror('Web GUI抓取失敗',str(exc)))
        finally:
            if client: client.close()
            self.login_in_progress=False

    def _show_web(self):
        s=self.status
        self.vars['web_model'].set(s.system.get('Device Name',''))
        self.vars['web_sn'].set(s.system.get('Serial Number',''))
        self.vars['web_mac'].set(s.lan.get('MAC Address',''))
        self.vars['firmware'].set(s.system.get('Firmware Version',''))
        self.vars['web_ssid'].set(s.wireless.get('SSID',''))
        key=s.wireless.get('WPA Key','')
        self.vars['web_wpa'].set(f"********  (Len={len(key)}, Hash={key_fingerprint(key)})" if key else '')
        if self.scanned_device_id:
            web_sn=(s.system.get('Serial Number','') or '').strip().upper()
            if web_sn!=self.scanned_device_id:
                self.lookup_meta['web_sn_match']='FAIL'
                self.sn_state.configure(text=f'Web S/N FAIL：掃描={self.scanned_device_id}，Web={web_sn}',bootstyle=DANGER)
                self.logs.test.info('T606 Web Serial Matches Scanned Serial FAIL scanned=%s web=%s',self.scanned_device_id,web_sn)
                self.logs.execution.error('FAIL_DEVICE_ID_MISMATCH scanned=%s web=%s',self.scanned_device_id,web_sn)
                messagebox.showerror('DUT S/N 不一致','掃描 S/N 與 Web GUI Serial Number 不一致，已停止後續自動流程。')
                return
            self.lookup_meta['web_sn_match']='PASS'
            self.sn_state.configure(text='S/N、Password、Web S/N：PASS',bootstyle=SUCCESS)
            self.logs.test.info('T606 Web Serial Matches Scanned Serial PASS scanned=%s web=%s',self.scanned_device_id,web_sn)
        if hasattr(self,'fqc_flow_tab'):
            self.fqc_flow_tab.on_web_identity_available(
                s.system.get('Serial Number',''),
                s.lan.get('MAC Address',''),
            )
        self._run_wan_check()
        self.web_state.configure(text='Web、SSID、WPA Key、WAN 資料取得完成',bootstyle=SUCCESS)
        self.compare()



    def _run_wan_check(self):
        try:
            profile=load_profile(self.wan_profile_path)
            self.wan_check=compare_wan_default(self.status.wan,profile)
            self.vars['wan_result'].set(
                f"{self.wan_check.result} "
                f"(Expected={self.wan_check.expected_count}, Actual={self.wan_check.actual_count})"
            )
            self.logs.execution.info(
                'WAN_DEFAULT_COMPARE_COMPLETE result=%s profile=%s expected=%s actual=%s errors=%s warnings=%s',
                self.wan_check.result,self.wan_check.profile_name,self.wan_check.expected_count,
                self.wan_check.actual_count,self.wan_check.error_count,self.wan_check.warning_count
            )
            for index,entry in enumerate(self.status.wan,1):
                self.logs.debug.info('WAN_PARSED index=%s data=%s',index,entry)
            for issue in self.wan_check.issues:
                self.logs.test.info(
                    'WAN_CHECK interface=%s field=%s expected=%s actual=%s severity=%s reason=%s',
                    issue.interface,issue.field,issue.expected,issue.actual,issue.severity,issue.reason_code
                )
            self.logs.test.info(
                'T510 WAN Default Overall RESULT=%s expected=%s actual=%s',
                self.wan_check.result,self.wan_check.expected_count,self.wan_check.actual_count
            )
        except Exception as exc:
            self.wan_check=WanCheckResult(result='REVIEW',reason=str(exc))
            self.vars['wan_result'].set('REVIEW')
            self.logs.debug.error('WAN_DEFAULT_CHECK_FAIL %s\n%s',exc,traceback.format_exc())

    def show_wan_details(self):
        dialog=tb.Toplevel(self.root)
        dialog.title('WAN Default Setting Check 明細')
        dialog.geometry('1050x600')
        summary=tb.Label(
            dialog,
            text=f"Profile: {self.wan_check.profile_name} | Result: {self.wan_check.result} | "
                 f"Expected: {self.wan_check.expected_count} | Actual: {self.wan_check.actual_count}",
            font=('Microsoft JhengHei',12,'bold')
        )
        summary.pack(fill=X,padx=8,pady=8)
        cols=('interface','vlan','type','protocol','ip','gateway','status')
        tree=tb.Treeview(dialog,columns=cols,show='headings',height=15)
        labels=[('interface','Interface',150),('vlan','VLAN ID',80),('type','Connection Type',130),
                ('protocol','Protocol',100),('ip','IP Address',150),('gateway','Gateway',150),('status','Status',80)]
        for key,title,width in labels:
            tree.heading(key,text=title); tree.column(key,width=width,anchor=W)
        for entry in self.status.wan if self.status else []:
            tree.insert('',END,values=(
                entry.get('interface',''),entry.get('vlan_id',''),entry.get('connection_type',''),
                entry.get('protocol',''),entry.get('ip_address',''),entry.get('gateway',''),entry.get('status','')
            ))
        tree.pack(fill=BOTH,expand=True,padx=8,pady=5)
        issue_box=tb.Text(dialog,height=8,font=('Consolas',10))
        issue_box.pack(fill=X,padx=8,pady=8)
        issue_box.insert('1.0',self.wan_check.detail_text())
        issue_box.configure(state='disabled')

    def scan_cameras(self,show=True):
        found=self.camera.scan(); vals=[f'Camera {i}' for i in found]; self.camera_combo['values']=vals
        if vals and self.vars['camera'].get() not in vals:self.vars['camera'].set(vals[0])
        if show:messagebox.showinfo('Camera',f"找到：{', '.join(vals) if vals else '無'}")

    def toggle_camera(self):
        if self.camera.cap:
            self.stop_live(); self.camera.close(); self.preview.configure(image='',text='Camera stopped'); return
        idx=int(self.vars['camera'].get().split()[-1]) if self.vars['camera'].get() else 0
        if not self.camera.open(idx):messagebox.showerror('Camera','無法開啟 Camera'); return
        self.update_preview()

    def update_preview(self):
        ok,frame=self.camera.read()
        if ok:
            self.last_frame=frame.copy()
            rgb=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB); image=Image.fromarray(rgb); image.thumbnail((700,500))
            photo=ImageTk.PhotoImage(image); self.preview.configure(image=photo,text=''); self.preview.image=photo
        if self.camera.cap:self.preview_job=self.root.after(30,self.update_preview)

    def autofocus(self):
        ok,val=self.camera.autofocus()
        self.logs.execution.info('AUTOFOCUS set_ok=%s readback=%s',ok,val)
        messagebox.showinfo('自動對焦',f'設定結果={ok}\n回讀值={val}')

    def toggle_live(self):
        if self.live_active: self.stop_live()
        else:
            if not self.camera.cap:
                messagebox.showwarning('即時辨識','請先啟動 Camera'); return
            if not self.status:
                messagebox.showwarning('即時辨識','請先抓取 Web GUI 資料'); return
            self.live_active=True; self.live_button.configure(text='停止即時自動辨識',bootstyle=DANGER)
            self.live_state.configure(text='即時辨識：執行中；PASS 欄位將自動鎖定')
            self.logs.execution.info('LIVE_SCAN_START confirmations=%d',self.locks.required_confirmations)
            self.schedule_live()

    def stop_live(self):
        self.live_active=False; self.live_button.configure(text='開始即時自動辨識',bootstyle=WARNING)
        self.live_state.configure(text='即時辨識：停止')
        if self.live_job:
            try:self.root.after_cancel(self.live_job)
            except Exception:pass
            self.live_job=None
        self.logs.execution.info('LIVE_SCAN_STOP')

    def schedule_live(self):
        if not self.live_active:return
        if not self.live_busy and self.last_frame is not None and not self.locks.all_locked():
            self.live_busy=True
            frame=self.last_frame.copy()
            threading.Thread(target=self._live_worker,args=(frame,),daemon=True).start()
        self.live_job=self.root.after(750,self.schedule_live)

    def _live_worker(self,frame):
        try:
            codes=decode_barcodes(frame)
            text=ocr_frame(frame,self.ocr_runtime) if self.ocr_runtime.available else ''
            found=parse_label_text(text,codes,'camera/live')
            self.root.after(0,lambda:self._merge_candidate(found,codes,text))
        except Exception as exc:
            self.logs.debug.error('LIVE_SCAN_FAIL %s\n%s',exc,traceback.format_exc())
        finally:
            self.live_busy=False

    def _candidate_passes(self,name,value):
        if not self.status or not value:return False
        temp=LabelData(
            serial_number=value if name=='serial_number' else self.label.serial_number,
            mac_address=value if name=='mac_address' else self.label.mac_address,
            ssid=value if name=='ssid' else self.label.ssid,
            wifi_password=value if name=='wifi_password' else self.label.wifi_password,
            gpon_sn=value if name=='gpon_sn' else self.label.gpon_sn,
        )
        row_by_field={r.field:r for r in compare_device(self.status,temp)}
        mapping={'serial_number':'Serial Number','mac_address':'LAN MAC','ssid':'SSID','wifi_password':'WPA Key','gpon_sn':'GPON SN'}
        return row_by_field[mapping[name]].result=='PASS'

    def _merge_candidate(self,found,codes,text):
        pairs=[('serial_number','label_sn'),('mac_address','label_mac'),('ssid','label_ssid'),
               ('wifi_password','label_wpa'),('gpon_sn','label_gpon_sn')]
        changed=False
        for name,var_key in pairs:
            if self.locks.is_locked(name):continue
            value=getattr(found,name,'')
            if not value:continue
            passes=self._candidate_passes(name,value)
            locked=self.locks.offer(name,value,passes)
            if passes:
                setattr(self.label,name,value); self.vars[var_key].set(value); changed=True
            self.lock_labels[name].configure(
                text=self.locks.status(name),
                bootstyle=SUCCESS if locked else (INFO if passes else WARNING),
            )
            self.logs.debug.info('FIELD_CANDIDATE field=%s pass=%s lock=%s value_hash=%s',
                                 name,passes,locked,key_fingerprint(value) if name=='wifi_password' else value)
            if locked:self.logs.execution.info('FIELD_LOCKED field=%s',name)
        # Model is a controlled fixed production value. Camera/OCR may detect
        # text, but it must never overwrite the configured GRG-4297u value.
        self.label.model=FIXED_LABEL_MODEL
        self.vars['label_model'].set(FIXED_LABEL_MODEL)
        self._show_raw(codes,text,found)
        if changed:self.compare()
        if self.locks.all_locked() and self.wan_check.result in ('PASS','WARN'):
            self.live_state.configure(text='全部必要欄位已 LOCK；自動儲存')
            self.stop_live()
            if not self.auto_saved:
                self.auto_saved=True; self.root.after(200,self.save)

    def focus_scanner(self):
        self.nb.select(self.scan_tab); self.scanner_entry.focus_force()
        self.scanner_state.configure(text='Scanner 狀態：等待條碼輸入（焦點已鎖定）',bootstyle=SUCCESS)

    def on_scanner_enter(self,event=None):
        raw=self.scanner_entry.get(); self.scanner_entry.delete(0,END); rec=self.scanner.add(raw)
        if not rec:return 'break'
        masked=raw if not raw.upper().startswith('WIFI:') else raw.split('P:',1)[0]+'P:********;;'
        self.scanner_text.insert(END,f'[{rec.category}] {masked}' + (' [DUPLICATE]' if rec.duplicate else '')+'\n')
        self.scanner_text.see(END)
        self.logs.execution.info('BARCODE_RECEIVED category=%s duplicate=%s value=%s',rec.category,rec.duplicate,masked)
        self.scanner_state.configure(text=f'Scanner 狀態：已收到 {len(self.scanner.records)} 筆')
        self.apply_scanner_records()
        self.scanner_entry.focus_force(); return 'break'

    def apply_scanner_records(self):
        values=records_to_values(self.scanner.records)
        found=parse_label_text('',values,'hid_scanner')
        # Scanner is deterministic; offer twice so a valid PASS locks immediately.
        self._merge_candidate(found,values,'')
        self._merge_candidate(found,values,'')
        self.logs.test.info('SCANNER_PARSE sn=%s mac=%s ssid=%s wpa_hash=%s gpon=%s',
                            found.serial_number,found.mac_address,found.ssid,key_fingerprint(found.wifi_password),found.gpon_sn)

    def _show_raw(self,codes,text,label):
        safe_codes=[x if not x.upper().startswith('WIFI:') else x.split('P:',1)[0]+'P:********;;' for x in codes]
        self.raw_text.delete('1.0',END)
        self.raw_text.insert(END,'BARCODES/SCANNER:\n'+'\n'.join(safe_codes)+
            '\n\nSSID: '+label.ssid+
            '\nWPA Key: '+('********' if label.wifi_password else '')+
            '\nGPON SN: '+label.gpon_sn+
            '\n\nOCR:\n'+text)

    def clear_scanner(self):
        self.scanner.clear(); self.scanner_entry.delete(0,END); self.scanner_text.delete('1.0',END)
        self.scanner_state.configure(text='Scanner 狀態：已清除')

    def unlock_all(self):
        self.locks.reset(); self.auto_saved=False
        for label in self.lock_labels.values():label.configure(text='WAIT',bootstyle=SECONDARY)
        self.logs.execution.info('FIELD_LOCKS_RESET')

    def clear_label(self):
        for k in ['label_sn','label_mac','label_ssid','label_wpa','label_gpon_sn']:
            self.vars[k].set('')
        self.vars['label_model'].set(FIXED_LABEL_MODEL)
        self.raw_text.delete('1.0',END)
        self.label=LabelData(model=FIXED_LABEL_MODEL, source='fixed_default')
        self.unlock_all()
        self.logs.execution.info(
            'LABEL_MODEL_SOURCE=FIXED_DEFAULT LABEL_MODEL_EXPECTED=%s',
            FIXED_LABEL_MODEL,
        )

    def compare(self):
        if not self.status:return
        self.vars['label_model'].set(FIXED_LABEL_MODEL)
        self.label.model=FIXED_LABEL_MODEL
        self.logs.debug.info(
            'LABEL_MODEL_COMPARE source=FIXED_DEFAULT expected=%s web=%s',
            FIXED_LABEL_MODEL,
            self.vars['web_model'].get(),
        )
        self.label.serial_number=self.vars['label_sn'].get()
        self.label.mac_address=self.vars['label_mac'].get()
        self.label.ssid=self.vars['label_ssid'].get()
        self.label.wifi_password=self.vars['label_wpa'].get()
        self.label.gpon_sn=self.vars['label_gpon_sn'].get()
        self.rows=compare_device(self.status,self.label)
        label_result=overall_result(self.rows)
        result=label_result
        if self.wan_check.result=='FAIL': result='FAIL'
        elif self.wan_check.result=='REVIEW' and result not in ('FAIL',): result='REVIEW'
        elif self.wan_check.result=='WARN' and result=='PASS': result='WARN'
        for item in self.tree.get_children():self.tree.delete(item)
        for row in self.rows:
            web=row.web_raw; label=row.label_raw
            if row.field=='WPA Key':
                web=f"******** (Len={len(row.web_raw)}, Hash={key_fingerprint(row.web_raw)})" if row.web_raw else ''
                label=f"******** (Len={len(row.label_raw)}, Hash={key_fingerprint(row.label_raw)})" if row.label_raw else ''
            self.tree.insert('',END,values=(row.field,web,label,row.result,row.reason),tags=(row.result,))
        wan_web=f"{self.wan_check.profile_name} / {self.wan_check.expected_count} entries"
        wan_actual=f"{self.wan_check.actual_count} entries"
        self.tree.insert('',END,values=('WAN Default Setting',wan_web,wan_actual,self.wan_check.result,self.wan_check.reason),tags=(self.wan_check.result,))
        for tag,color in [('PASS','#d8f3dc'),('FAIL','#ffd6d6'),('REVIEW','#fff3bf'),('WARN','#ffe0a3'),('INFO','#e7f5ff')]:
            self.tree.tag_configure(tag,background=color)
        style={'PASS':'success','FAIL':'danger','REVIEW':'warning','WARN':'warning'}[result]
        self.overall_label.configure(text=f'Overall: {result}',bootstyle=style)
        for row in self.rows:self.logs.test.info('FIELD=%s RESULT=%s REASON=%s',row.field,row.result,row.reason)

        # Label comparison completion is an event source for C04.
        # C04 uses label_result (not WAN Default) and synchronizes immediately.
        if hasattr(self,'fqc_flow_tab'):
            self.fqc_flow_tab.on_verification_result(label_result)

    def save(self):
        if not self.rows or not self.status:
            messagebox.showwarning('儲存','資料尚未完成'); return
        result=overall_result(self.rows)
        if self.wan_check.result=='FAIL': result='FAIL'
        elif self.wan_check.result=='REVIEW' and result not in ('FAIL',): result='REVIEW'
        elif self.wan_check.result=='WARN' and result=='PASS': result='WARN'
        save_evidence(self.logs.run_dir,self.status,self.label,self.rows,self.wan_check)
        path=append_excel(self.base,self.vars['ip'].get(),self.status,self.label,self.rows,result,self.logs.run_dir,self.wan_check,self.lookup_meta)
        self.logs.execution.info('SAVE_COMPLETE overall=%s excel=%s',result,path)
        auto_notice(self.root, '完成', f'已儲存：\n{path}')

    def new_record(self):
        self.stop_live(); self.status=None; self.rows=[]; self.clear_label(); self.clear_scanner(); self.raw_pages={}
        for k in ['web_model','web_sn','web_mac','firmware','web_ssid','web_wpa','wan_result']:self.vars[k].set('')
        self.wan_check=WanCheckResult(); self.vars['scan_sn'].set(''); self.clear_credentials()
        for item in self.tree.get_children():self.tree.delete(item)
        self.overall_label.configure(text='等待比對'); self.web_state.configure(text='尚未抓取')
        self.logs=RunLogger(self.base); self.logs.execution.info('NEW_INSPECTION'); self.sn_entry.focus_force()

    def close(self):
        self.stop_live(); self.camera.close(); self.logs.execution.info('APPLICATION_CLOSE'); self.root.destroy()

def run():
    root=tb.Window(themename='flatly')
    try:
        icon=base_dir()/'HD.ico'
        if icon.exists():root.iconbitmap(str(icon))
    except Exception:pass
    MainWindow(root); root.mainloop()
