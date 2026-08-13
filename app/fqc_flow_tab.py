from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading
import time
import traceback

import ttkbootstrap as tb
from ttkbootstrap.constants import *
from tkinter import messagebox

from router_oqc.client import RouterClient
from .comparison import overall_result
from .fqc_session import FQCSession, STEP_ORDER, STEP_LABELS, STEP_CODE_MAP
from .fqc_reporting import append_fqc_report, update_fqc_report_after_retest
from .manual_test_step import ManualTestDialog
from .c01_restore_dialog import C01RestoreDialog
from .wan_flow_service import WanBridgeFlowService
from .notifications import auto_notice
from .identity_guard import check_sn_range, check_mac, duplicate_counts, record_history, validate_profile
from .reporting import sync_label_verification_final


PHASE_MAP = {
    "A": "PHASE A — ONLINE / AUTOMATION",
    "B": "PHASE B — OFFLINE / MANUAL",
    "C": "PHASE C — FACTORY RESET",
}


class FQCFlowTab:
    def __init__(self, parent, main_window):
        self.parent = parent
        self.main = main_window
        self.config = main_window.configuration_tab
        self.session = None

        # Global-abort lifecycle state MUST be initialized before any method can
        # increment/read it. Do not use += here: no Session exists yet.
        self._session_generation = 0
        self._abort_requested = False

        self.router_ready_running = False
        self.label_workspace_opened = False
        self._a01_run_seq = 0
        self._a01_service = None
        self._manual_dialog_active = False
        self._modal_active = False
        self._modal_name = ""
        self._auto_finalize_pending = False
        self._auto_finalize_generation = 0
        self.last_completed_sn = ""
        self.last_completed_status = ""
        self.last_completed_time = ""

        self.vars = {
            "session": tb.StringVar(value="尚未建立 FQC Session"),
            "current": tb.StringVar(value="請先掃描 S/N 並建立 FQC Session"),
            "overall": tb.StringVar(value="Overall：WAIT"),
            "connection": tb.StringVar(value="Connection：ROUTER_ONLINE"),
            "identity": tb.StringVar(value="Identity Guard：DISABLED"),
            "phase": tb.StringVar(value="PHASE A — ONLINE / AUTOMATION"),
            "retest_code": tb.StringVar(value=""),
            "retest_status": tb.StringVar(value="單項重測：A01~C05 全部完成後可使用"),
        }
        self._build()

    def _build(self):
        top = tb.Labelframe(self.parent, text="FQC Production Flow", padding=10)
        top.pack(fill=X, padx=8, pady=8)

        tb.Label(top, text="Password Database").grid(row=0, column=0, sticky=W, pady=4)
        tb.Entry(
            top,
            textvariable=self.main.vars["password_db_path"],
            width=58,
            state="readonly",
        ).grid(row=0, column=1, sticky=EW, pady=4)
        tb.Button(
            top,
            text="選擇 DB",
            command=self.main.select_password_database,
            width=10,
        ).grid(row=0, column=2, padx=5)

        tb.Label(top, text="DUT S/N").grid(row=1, column=0, sticky=W, pady=4)
        self.sn_entry = tb.Entry(
            top,
            textvariable=self.main.vars["scan_sn"],
            width=58,
        )
        self.sn_entry.grid(row=1, column=1, sticky=EW, pady=4)
        self.sn_entry.bind("<Return>", lambda e: self.prepare_device())
        tb.Button(
            top,
            text="確認 S/N",
            command=self.prepare_device,
            bootstyle=PRIMARY,
            width=10,
        ).grid(row=1, column=2, padx=5)

        tb.Label(top, textvariable=self.vars["session"]).grid(
            row=2, column=0, columnspan=3, sticky=W, pady=4
        )
        tb.Label(top, textvariable=self.vars["connection"]).grid(
            row=3, column=0, columnspan=3, sticky=W, pady=4
        )
        self.identity_label=tb.Label(top, textvariable=self.vars["identity"])
        self.identity_label.grid(
            row=4, column=0, columnspan=3, sticky=W, pady=(2,4)
        )
        top.columnconfigure(1, weight=1)

        main = tb.Frame(self.parent, padding=(8, 0, 8, 8))
        main.pack(fill=BOTH, expand=True)
        main.columnconfigure(0, weight=3)
        main.columnconfigure(1, weight=2)
        main.rowconfigure(0, weight=1)

        table_frame = tb.Labelframe(main, text="FQC 流程狀態", padding=8)
        table_frame.grid(row=0, column=0, sticky=NSEW, padx=(0, 6))

        cols = ("phase", "id", "item", "status", "actual", "reason")
        self.tree = tb.Treeview(table_frame, columns=cols, show="headings", height=20)
        headers = {
            "phase": "Phase", "id": "Step", "item": "Test Item",
            "status": "Status", "actual": "Actual", "reason": "Detail",
        }
        widths = {
            "phase": 75, "id": 70, "item": 220,
            "status": 110, "actual": 150, "reason": 330,
        }
        for c in cols:
            self.tree.heading(c, text=headers[c])
            self.tree.column(c, width=widths[c], anchor=W if c in {"item", "reason"} else CENTER)
        self.tree.pack(fill=BOTH, expand=True)

        for tag, bg in [
            ("WAIT", "#E6E6E6"),
            ("READY", "#D9ECFF"),
            ("TESTING", "#D9ECFF"),
            ("ACTION_REQUIRED", "#FFF2CC"),
            ("PASS", "#DDF4DD"),
            ("RETEST_PASS", "#FCE4C6"),
            ("FAIL", "#F8D7DA"),
            ("ERROR", "#F8D7DA"),
            ("REVIEW", "#FFF2CC"),
            ("SKIPPED", "#E2E3E5"),
        ]:
            self.tree.tag_configure(tag, background=bg)

        right = tb.Labelframe(main, text="Current Action", padding=10)
        right.grid(row=0, column=1, sticky=NSEW, padx=(6, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)
        right.rowconfigure(1, weight=0)
        right.rowconfigure(2, weight=0)

        # Growable operator content. If vertical space becomes tight, this area
        # may be clipped first; the production action bar below always remains visible.
        right_body = tb.Frame(right)
        right_body.grid(row=0, column=0, sticky=NSEW)
        right_body.columnconfigure(0, weight=1)

        tb.Label(
            right_body,
            textvariable=self.vars["phase"],
            font=("Microsoft JhengHei", 12, "bold"),
        ).pack(anchor=W, pady=(0, 6))
        tb.Label(
            right_body,
            textvariable=self.vars["current"],
            wraplength=500,
            justify=LEFT,
            font=("Microsoft JhengHei", 11),
        ).pack(anchor=W, fill=X, pady=5)

        self.run_btn = tb.Button(
            right_body,
            text="執行 / 繼續目前步驟",
            bootstyle=SUCCESS,
            command=self.run_current_step,
            width=28,
        )
        self.run_btn.pack(anchor=W, pady=5)

        tb.Button(
            right_body,
            text="開啟單項 Configuration Tool",
            command=lambda: self.main.main_nb.select(self.main.config_page),
            bootstyle=INFO,
            width=28,
        ).pack(anchor=W, pady=3)

        tb.Button(
            right_body,
            text="開啟 Label Verification Tool",
            command=lambda: self.main.main_nb.select(self.main.verify_page),
            bootstyle=INFO,
            width=28,
        ).pack(anchor=W, pady=3)

        # V1.0.9 fixed Retest panel. It is independent from Current Action
        # text height and therefore remains fully visible at A/B Checkpoint.
        self.retest_box = tb.Labelframe(right, text="Step Jump / 單項重測", padding=7)
        self.retest_box.grid(row=1, column=0, sticky=EW, pady=(6, 2))
        self.retest_box.columnconfigure(0, weight=1)

        row = tb.Frame(self.retest_box)
        row.grid(row=0, column=0, sticky=EW)
        tb.Label(row, text="Step Code").pack(side=LEFT)
        self.retest_entry = tb.Entry(row, textvariable=self.vars["retest_code"], width=8)
        self.retest_entry.pack(side=LEFT, padx=5)
        self.retest_entry.bind("<Return>", lambda e: self.run_step_retest())
        self.retest_btn = tb.Button(
            row, text="執行單項重測", command=self.run_step_retest,
            bootstyle=WARNING, width=13
        )
        self.retest_btn.pack(side=LEFT, padx=3)
        self.retest_cancel_btn = tb.Button(
            row, text="取消重測", command=self.cancel_step_retest,
            bootstyle=SECONDARY, width=9, state=DISABLED
        )
        self.retest_cancel_btn.pack(side=LEFT, padx=3)

        tb.Label(
            self.retest_box,
            textvariable=self.vars["retest_status"],
            wraplength=490,
            justify=LEFT,
        ).grid(row=1, column=0, sticky=EW, pady=(5, 0))

        # Fixed production action area remains independent from Current Action
        # and from the dedicated Step Jump panel.
        self.fixed_action_frame = tb.Frame(right, padding=(0, 5, 0, 0))
        self.fixed_action_frame.grid(row=2, column=0, sticky=EW)
        self.fixed_action_frame.columnconfigure(0, weight=1)

        tb.Separator(self.fixed_action_frame).grid(row=0, column=0, sticky=EW, pady=(0, 5))

        self.overall_label = tb.Label(
            self.fixed_action_frame,
            textvariable=self.vars["overall"],
            font=("Microsoft JhengHei", 18, "bold"),
            bootstyle=SECONDARY,
        )
        self.overall_label.grid(row=1, column=0, sticky=W, pady=(2, 5))

        self.finish_btn = tb.Button(
            self.fixed_action_frame,
            text="完成 FQC / 儲存 Final Report",
            command=self.finish_session,
            bootstyle=PRIMARY,
            width=28,
        )
        self.finish_btn.grid(row=2, column=0, sticky=EW, pady=3)

        self.next_btn = tb.Button(
            self.fixed_action_frame,
            text="開始下一台",
            command=self.start_next_dut,
            bootstyle=SUCCESS,
            width=28,
            state=DISABLED,
        )
        self.next_btn.grid(row=3, column=0, sticky=EW, pady=3)

        self.abort_btn = tb.Button(
            self.fixed_action_frame,
            text="中止本台 FQC",
            command=self.abort_session,
            bootstyle=DANGER,
            width=28,
        )
        self.abort_btn.grid(row=4, column=0, sticky=EW, pady=(3, 0))

        self._refresh()


    def _identity_profile(self):
        profile=dict(self.main.settings.data.get("identity_guard",{}) or {})
        profile.setdefault("enabled",False)
        profile.setdefault("sn_start","")
        profile.setdefault("sn_end","")
        profile.setdefault("mac_start","")
        profile.setdefault("mac_end","")
        profile.setdefault("mac_step",1)
        return profile

    def _update_identity_display(self):
        if not self.session:
            profile=self._identity_profile()
            if profile.get("enabled",False):
                self.vars["identity"].set(
                    f"Identity Guard：ENABLED | S/N {profile.get('sn_start','')} ~ {profile.get('sn_end','')} | "
                    f"MAC {profile.get('mac_start','')} ~ {profile.get('mac_end','')} / Step {profile.get('mac_step',1)}"
                )
                self.identity_label.configure(bootstyle=INFO)
            else:
                self.vars["identity"].set("Identity Guard：DISABLED")
                self.identity_label.configure(bootstyle=SECONDARY)
            return

        g=self.session.identity_guard or {}
        enabled=bool(g.get("enabled",False))
        if not enabled:
            self.vars["identity"].set("Identity Guard：DISABLED")
            self.identity_label.configure(bootstyle=SECONDARY)
            return
        blocking=g.get("blocking_result","PENDING")
        self.vars["identity"].set(
            "Identity Guard：%s | S/N Range=%s | MAC Range=%s | MAC Step=%s | Duplicate INFO S/N=%s MAC=%s"
            % (
                blocking,
                g.get("sn_range","PENDING"),
                g.get("mac_range","PENDING"),
                g.get("mac_step","PENDING"),
                g.get("sn_duplicate_count",0),
                g.get("mac_duplicate_count",0),
            )
        )
        style={"PASS":SUCCESS,"FAIL":DANGER,"PENDING":WARNING}.get(blocking,SECONDARY)
        self.identity_label.configure(bootstyle=style)

    def on_web_identity_available(self, web_sn, web_mac):
        """Evaluate MAC Range/Step whenever Web GUI identity becomes available."""
        if not self.session:
            return
        if self._is_aborted():
            return
        profile=self.session.identity_guard.get("profile",{}) or self._identity_profile()
        if not profile.get("enabled",False):
            self.session.set_identity_guard(
                enabled=False,
                mac_value=web_mac or "",
                mac_range="SKIP",
                mac_step="SKIP",
            )
            self._update_identity_display()
            return

        mac_display,mac_range,mac_step,reason=check_mac(web_mac,profile)
        sn_dup,mac_dup=duplicate_counts(
            self.main.base,
            sn=self.session.device_id,
            mac=mac_display,
            exclude_session_id=self.session.session_id,
        )
        self.session.set_identity_guard(
            enabled=True,
            mac_value=mac_display,
            mac_range=mac_range,
            mac_step=mac_step,
            mac_reason=reason,
            sn_duplicate_count=sn_dup,
            mac_duplicate_count=mac_dup,
        )
        self.session.debug.info(
            "IDENTITY_MAC_DETAIL mac=%s range=%s step=%s reason=%s",
            mac_display,mac_range,mac_step,reason
        )
        if sn_dup:
            self.session.execution.warning(
                "DUPLICATE_SN_DETECTED sn=%s previous_count=%s action=INFO_ONLY",
                self.session.device_id,sn_dup
            )
        if mac_dup:
            self.session.execution.warning(
                "DUPLICATE_MAC_DETECTED mac=%s previous_count=%s action=INFO_ONLY",
                mac_display,mac_dup
            )
        self._update_identity_display()
        self._refresh()

        if mac_range=="FAIL" or mac_step=="FAIL":
            messagebox.showerror(
                "Production Identity Guard",
                "MAC Identity Guard FAIL\n\n"
                f"MAC：{mac_display}\n"
                f"MAC Range：{mac_range}\n"
                f"MAC Step：{mac_step}\n\n"
                f"{reason}\n\n"
                "此結果會納入 FQC Overall；Duplicate 僅記錄，不影響判定。"
            )

    def prepare_device(self):
        if self.session is not None:
            if self.session.report_saved:
                messagebox.showinfo(
                    "FQC Session",
                    "上一台 Final Report 已儲存。請等待/執行「開始下一台」，再掃描新的 S/N。",
                )
            else:
                messagebox.showwarning(
                    "FQC Session",
                    "目前已有 FQC Session，不能直接用新 S/N 覆蓋。\n"
                    "請先完成並儲存報告，或使用「中止本台 FQC」。",
                )
            return

        self.main.process_scanned_sn()
        device_id=self.main.scanned_device_id
        password=self.main.vars["password"].get()
        if not device_id or not password:
            return

        profile=self._identity_profile()
        errors=validate_profile(profile)
        if profile.get("enabled",False) and errors:
            messagebox.showerror(
                "Production Identity Guard",
                "Identity Guard 設定無效，禁止建立 FQC Session：\n\n"+";\n".join(errors)
            )
            self.main.logs.debug.error("IDENTITY_PROFILE_INVALID errors=%s",errors)
            self.sn_entry.focus_force()
            return

        sn_result,sn_reason=check_sn_range(device_id,profile)
        sn_dup,_=duplicate_counts(self.main.base,sn=device_id,mac="")
        self.main.logs.execution.info(
            "IDENTITY_SN_PRECHECK enabled=%s sn=%s range=%s duplicate_count=%s reason=%s",
            profile.get("enabled",False),device_id,sn_result,sn_dup,sn_reason
        )
        self.main.logs.test.info(
            "IDENTITY_SN_RANGE result=%s duplicate_info=%s",
            sn_result,sn_dup
        )

        if profile.get("enabled",False) and sn_result!="PASS":
            messagebox.showerror(
                "Production Identity Guard",
                f"S/N Range FAIL\n\nS/N：{device_id}\n{sn_reason}\n\n禁止建立 FQC Session。"
            )
            self.sn_entry.focus_force()
            self.sn_entry.selection_range(0,END)
            return

        # Duplicate is intentionally INFO-only. Repeated DUT tests are allowed
        # without the old duplicate confirmation gate.
        if sn_dup:
            self.main.logs.execution.warning(
                "DUPLICATE_SN_DETECTED sn=%s previous_count=%s action=INFO_ONLY_ALLOW_RETEST",
                device_id,sn_dup
            )

        self._sync_config_credentials()
        model=self.main.vars["web_model"].get().strip()
        self._session_generation+=1
        self._abort_requested=False
        self.session=FQCSession(self.main.base,device_id,model)
        self.session.verification_run_dir=str(self.main.logs.run_dir)
        self.session.set_identity_guard(
            enabled=bool(profile.get("enabled",False)),
            profile=profile,
            sn_value=device_id,
            sn_range=sn_result,
            sn_reason=sn_reason,
            mac_value="",
            mac_range="PENDING" if profile.get("enabled",False) else "SKIP",
            mac_step="PENDING" if profile.get("enabled",False) else "SKIP",
            sn_duplicate_count=sn_dup,
            mac_duplicate_count=0,
        )

        self.vars["session"].set(
            f"Session：{self.session.session_id} / S/N：{device_id}"
        )
        self.vars["connection"].set("Connection：ROUTER_ONLINE")
        self.next_btn.configure(state=DISABLED)
        self.finish_btn.configure(state=NORMAL)
        self._update_identity_display()
        self._update_current_text()
        self._refresh()
        self.session.execution.info(
            "DEVICE_PREPARED password_lookup=PASS identity_sn_range=%s duplicate_info=%s verification_run_dir=%s",
            sn_result,sn_dup,self.session.verification_run_dir
        )

        # If Web GUI was fetched very quickly before Session creation, consume it now.
        web_mac=self.main.vars["web_mac"].get().strip()
        web_sn=self.main.vars["web_sn"].get().strip()
        if web_mac:
            self.on_web_identity_available(web_sn,web_mac)

        messagebox.showinfo(
            "FQC Production Flow",
            "FQC Session 已建立。\n"
            f"Identity S/N Range：{sn_result}\n"
            f"Duplicate S/N：{sn_dup}（INFO ONLY）\n\n"
            "請按「執行 / 繼續目前步驟」。",
        )

    def _sync_config_credentials(self):
        self.config.vars["db"].set(self.main.vars["password_db_path"].get())
        self.config.vars["sn"].set(self.main.vars["scan_sn"].get())
        self.config.vars["ip"].set(self.main.vars["ip"].get())
        self.config.vars["protocol"].set(self.main.vars["protocol"].get())
        self.config.vars["user"].set(self.main.vars["user"].get())


    def _enter_modal(self, name):
        if self._modal_active:
            if self.session:
                self.session.debug.info(
                    "MODAL_REENTRY_BLOCKED active=%s requested=%s",
                    self._modal_name,
                    name,
                )
            return False
        self._modal_active = True
        self._modal_name = name
        if self.session:
            self.session.execution.info("MODAL_OPEN name=%s", name)
        try:
            self.run_btn.configure(state=DISABLED)
            self.retest_btn.configure(state=DISABLED)
        except Exception:
            pass
        return True

    def _leave_modal(self, name):
        if self.session:
            self.session.execution.info("MODAL_CLOSE name=%s", name)
        self._modal_active = False
        self._modal_name = ""
        self._refresh()

    def _askyesno_guarded(self, name, title, message):
        if not self._enter_modal(name):
            return False
        try:
            return bool(messagebox.askyesno(title, message))
        finally:
            self._leave_modal(name)

    def run_current_step(self):
        if self._modal_active:
            if self.session:
                self.session.debug.info(
                    "RUN_CURRENT_STEP_IGNORED reason=MODAL_ACTIVE modal=%s",
                    self._modal_name,
                )
            return
        # ManualTestDialog runs a nested Tk event loop. Scanner/Enter must not
        # re-enter this method and create a second PASS/FAIL dialog underneath.
        if self._manual_dialog_active:
            if self.session:
                self.session.debug.info("RUN_CURRENT_STEP_IGNORED reason=MANUAL_DIALOG_ACTIVE")
            return
        if self._is_aborted():
            messagebox.showwarning("FQC", "本台 FQC Session 已中止，請按「開始下一台」。")
            return
        if not self.session:
            messagebox.showwarning("FQC", "請先建立 FQC Session。")
            return

        # V1.0.7: an active Retest is a valid execution target. Do not deadlock it.
        if self.session.retest_step_id:
            self._execute_step(self.session.retest_step_id)
            return

        step=self.session.current_step_id
        if step is None:
            self.finish_session()
            return

        # B04 -> C01 is a deliberate review checkpoint. Phase C starts only after
        # the operator confirms A/B results and accepts Restore Default.
        if step=="C01_RESTORE_DEFAULT" and self.session.phase_ab_checkpoint:
            fail_review=[
                f"{sid[:3]} {self.session.steps[sid].label}: {self.session.steps[sid].status}"
                for sid in STEP_ORDER[:9]
                if self.session.steps[sid].status in {"FAIL","REVIEW","ERROR"}
            ]
            summary="\n".join(fail_review) if fail_review else "Phase A/B 目前沒有 FAIL / REVIEW / ERROR。"
            ok=self._askyesno_guarded(
                "PHASE_C_ENTRY",
                "進入 PHASE C — Restore Default",
                "Phase A / B 已完成。\n\n"
                f"{summary}\n\n"
                "進入 Phase C 後會執行 Restore Default，PON / WAN 測試環境會改變。\n"
                "如需重測 A01~B04，建議現在先使用 Step Jump。\n\n"
                "確認現在進入 Phase C？"
            )
            if not ok:
                self.vars["current"].set(
                    "PHASE A/B RETEST CHECKPOINT\n\n"
                    "可輸入 A01~A05、B01~B04 執行單項重測。\n"
                    "完成確認後，再按「執行 / 繼續目前步驟」進入 C01 Restore Default。"
                )
                self._refresh()
                return
            self.session.phase_ab_checkpoint=False
            self.session.phase_c_started=True
            self.session.execution.info("PHASE_C_ENTRY_CONFIRMED current_step=C01_RESTORE_DEFAULT")
            self.session.save()

        self._execute_step(step)

    def _execute_step(self, step):
        self._sync_config_credentials()
        try:
            if step=="A01_PON_TO_BRIDGE": self._run_wan_bridge()
            elif step=="A02_WLAN_CH36": self._run_wlan36()
            elif step=="A03_LAN_PORT": self._run_lan()
            elif step=="A04_PON_STATUS": self._run_pon_status()
            elif step=="A05_PON_THROUGHPUT":
                self._manual(step,"PON Throughput Test","請使用指定設備完成 PON Throughput 測試。",
                             "PON Throughput > 1.5 Gbps","Actual Throughput (Gbps，非必填)")
            elif step=="B01_WPS_BUTTON":
                self._enter_offline_and_manual(step,"WLAN WPS & Button Test",
                    "請先確認 PC ↔ DUT RJ-45 已拔除，再執行 WPS 配對與按鍵功能測試。")
            elif step=="B02_WLAN_PING":
                self._manual(step,"WLAN Ping Test","RJ-45 應維持拔除。請讓 PC / 測試設備透過 WLAN 連線 DUT，完成指定 Ping 測試。")
            elif step=="B03_FXS": self._manual(step,"FXS Check","請依 FQC SOP 完成 FXS 功能檢查。")
            elif step=="B04_USB": self._manual(step,"USB Check","請依 FQC SOP 完成 USB 功能檢查。")
            elif step=="C01_RESTORE_DEFAULT": self._restore_default_action()
            elif step=="C02_RJ45_LAN1": self._rj45_lan1_action()
            elif step=="C03_ROUTER_READY": self._start_router_ready()
            elif step=="C04_LABEL_CHECK": self._label_check()
            elif step=="C05_WAN_DEFAULT": self._wan_default_check()
        except Exception as exc:
            self.session.debug.error("%s\n%s",exc,traceback.format_exc())
            if self.session.retest_step_id==step:
                self.session.cancel_retest(f"technical error: {exc}")
                self.vars["retest_status"].set(f"{step[:3]} 重測發生技術錯誤，已保留原結果")
            else:
                self.session.set_step(step,"ERROR",reason=str(exc))
            self._refresh()
            messagebox.showerror("FQC",str(exc))

    def _retest_precondition(self, code):
        notes={
            "A01":"Router Online；RJ-45 已連接 DUT；確認允許重新套用 Bridge VLAN 160。",
            "A02":"Router Online；RJ-45 已連接 DUT；確認允許重新設定 5G Channel 36。",
            "A03":"Router Online；準備依序將 RJ-45 換接 LAN1~LAN4。",
            "A04":"Router Online；PON 光纖必須接上，才能取得有效 Tx/Rx/ONU/OMCI。",
            "A05":"PON 環境及 Throughput 測試設備已準備完成。",
            "B01":"依 SOP 拔除 RJ-45，準備執行 WPS / Button 人工檢查。",
            "B02":"RJ-45 已拔除；PC/測試設備已透過 WLAN 連接 DUT。",
            "B03":"FXS 測試設備及人工檢查條件已準備完成。",
            "B04":"USB 測試設備及人工檢查條件已準備完成。",
            "C01":"確認本次確實要重做 Restore Default；PON 光纖需先移除。",
            "C02":"DUT 已完成 Restore Default/reboot；準備將 RJ-45 插回 LAN1。",
            "C03":"DUT 已執行 Restore Default，RJ-45 已插回 LAN1。",
            "C04":"Router 已 Ready/Online；標籤與 Web GUI 資料可重新比對。",
            "C05":"Router 已完成 Restore Default 且 Ready；可重新讀取 WAN Default。",
        }
        return notes.get(code,"請確認此測項所需 DUT/線材/測試設備狀態正確。")


    def _confirm_ab_environment_recovery(self, code, step):
        """Gate A/B retest after Restore Default.

        This is intentionally an operator-confirmed recovery gate. It does not
        create fake A01/A02 Retest attempts; environment preparation is logged
        separately from formal test history.
        """
        msg=(
            f"{code} — {STEP_LABELS[step]}\n\n"
            "DUT 已進入過 PHASE C / Restore Default。\n"
            "重新測試 Phase A/B 前，請先恢復測試環境：\n\n"
            "• 接回 PON 光纖\n"
            "• RJ-45 連接 LAN1\n"
            "• Router 已 Ready / 可登入\n"
            "• WAN 已恢復為 Bridge VLAN 160\n"
            "• 5G WLAN Channel 已恢復為 36（需要 WLAN 環境的測項）\n\n"
            "這些動作只屬於 RETEST_ENV_PREP，不會新增 A01/A02 正式 Attempt。\n\n"
            "已完成以上環境恢復？"
        )
        ok=self._askyesno_guarded(
            "AB_RETEST_ENV_RECOVERY",
            "A/B Retest Environment Recovery",
            msg,
        )
        if not ok:
            self.session.execution.info("RETEST_ENV_PREP_CANCELLED target=%s",code)
            return False
        self.session.retest_environment_recovered=True
        self.session.connection_state="ROUTER_ONLINE"
        self.vars["connection"].set("Connection：ROUTER_ONLINE")
        self.session.execution.info(
            "RETEST_ENV_PREP_OPERATOR_CONFIRMED target=%s pon=connected rj45=lan1 router=ready bridge_vlan=160 wlan_ch=36",
            code
        )
        self.session.test.info("RETEST_ENV_PREP target=%s result=CONFIRMED formal_attempt=false",code)
        self.session.save()
        return True

    def _retest_allowed_now(self):
        if not self.session or self.session.session_status=="ABORTED" or self.session.retest_step_id:
            return False
        if self.session.phase_ab_checkpoint and not self.session.phase_c_started:
            return True
        return not self.session.final_gate_issues()

    def on_verification_result(self, label_result):
        """Synchronize Verification Tool label comparison to C04.

        V1.0.10 rules:
        - REVIEW caused by incomplete/invalid label data is non-terminal for C04.
          C04 remains ACTION_REQUIRED and waits for another fresh comparison.
        - PASS/FAIL completes the active normal or Retest C04.
        - Compatibility late-sync: if an older/previous C04 attempt already ended
          as REVIEW in the same DUT Session, a later fresh PASS/FAIL comparison may
          correct that C04 result in-place without advancing the normal flow again.
        """
        if not self.session or self._is_aborted():
            return

        step="C04_LABEL_CHECK"
        x=self.session.steps[step]
        active_retest=self.session.retest_step_id==step
        active_normal=self.session.current_step_id==step and self.label_workspace_opened

        # Only accept late correction for the exact same DUT.
        verification_sn=(getattr(self.main,"scanned_device_id","") or self.main.vars["scan_sn"].get()).strip()
        same_dut=not verification_sn or verification_sn==self.session.device_id
        late_review_sync=(
            x.completed
            and x.status=="REVIEW"
            and label_result in {"PASS","FAIL"}
            and same_dut
            and not active_retest
            and not active_normal
        )

        if not (active_retest or active_normal or late_review_sync):
            self.session.debug.info(
                "C04_VERIFICATION_RESULT_IGNORED result=%s active_normal=%s active_retest=%s late_review_sync=%s step_status=%s",
                label_result,active_normal,active_retest,late_review_sync,x.status
            )
            return

        if label_result not in {"PASS","FAIL","REVIEW"}:
            self.session.debug.warning("C04_VERIFICATION_RESULT_IGNORED result=%s",label_result)
            return

        nonpass=[r for r in self.main.rows if r.result!="PASS"]
        reason="; ".join(f"{r.field}:{r.reason}" for r in nonpass)
        evidence=str(self.main.logs.run_dir)

        # REVIEW is a temporary data-acquisition state for C04. Do not consume the
        # step or advance to C05. The operator can continue Camera/Scanner/manual
        # input and press Compare again.
        if label_result=="REVIEW" and (active_normal or active_retest):
            self.session.set_step(
                step,
                "ACTION_REQUIRED",
                reason=(
                    "Label資料尚未完整，C04 尚未結案；請補齊後再次執行比對。"
                    + (f" {reason}" if reason else "")
                ),
                actual="WAITING_FOR_COMPLETE_LABEL",
                evidence=evidence,
            )
            self.session.execution.info(
                "C04_REVIEW_DEFERRED retest=%s rows=%s nonpass=%s",
                active_retest,len(self.main.rows),len(nonpass)
            )
            self.session.test.info(
                "C04_REVIEW_DEFERRED result=REVIEW terminal=false reason=%s",
                reason
            )
            self.vars["current"].set(
                "C04 LABEL CHECK — WAITING\n\n"
                "目前比對結果為 REVIEW（資料尚未完整）。\n"
                "C04 不會結案，也不會進入 C05。\n"
                "請在 Verification Tool 補齊標籤資料後再次按「立即執行比對」。"
            )
            self._refresh()
            return

        # Fresh PASS/FAIL closes an active C04.
        if active_normal or active_retest:
            self.session.execution.info(
                "C04_VERIFICATION_SYNC result=%s retest=%s rows=%s deferred_review_resolved=true",
                label_result,active_retest,len(self.main.rows)
            )
            self.label_workspace_opened=False
            self._complete_and_advance(
                step,
                label_result,
                reason=reason,
                actual=label_result,
                evidence=evidence,
            )
            return

        # Compatibility / late result synchronization.
        # Do not add a fake Retest attempt and do not advance current_index.
        previous=x.status
        self.session.set_step(
            step,
            label_result,
            reason=reason,
            actual=label_result,
            evidence=evidence,
        )
        self.session.recalculate_completed_status()
        self.session.save()
        report_path=None
        if self.session.report_saved:
            report_path=update_fqc_report_after_retest(self.main.base,self.session)
            self.session.report_path=str(report_path)
            self.session.save()
            verification_path=sync_label_verification_final(self.main.base,self.session)
            self.session.execution.info(
                "LABEL_VERIFICATION_FINAL_SYNC source=C04_LATE result=%s path=%s",
                self.session.overall(),verification_path or "NOT_FOUND"
            )

        self.session.execution.info(
            "C04_LATE_RESULT_SYNC previous=%s current=%s overall=%s report=%s",
            previous,label_result,self.session.overall(),report_path or "NOT_YET_SAVED"
        )
        self.session.test.info(
            "C04_LATE_RESULT_SYNC previous=%s current=%s formal_retest=false",
            previous,label_result
        )
        self.vars["current"].set(
            "C04 LATE SYNC COMPLETE\n\n"
            f"Previous：{previous}\n"
            f"Current：{label_result}\n"
            f"Overall：{self.session.overall()}"
        )
        self.vars["retest_status"].set(
            f"C04 Verification 後續結果已同步：{previous} → {label_result}"
        )
        self._refresh()
        if self.session.report_saved:
            self._schedule_auto_next_saved_pass(trigger="C04_LATE_SYNC_SAVED")
        else:
            self._schedule_auto_finalize_if_pass(trigger="C04_LATE_SYNC")


    def run_step_retest(self):
        if self._modal_active:
            if self.session:
                self.session.debug.info(
                    "RUN_STEP_RETEST_IGNORED reason=MODAL_ACTIVE modal=%s",
                    self._modal_name,
                )
            return
        if not self.session:
            messagebox.showwarning("單項重測","請先建立 DUT FQC Session。")
            return
        if self._is_aborted():
            messagebox.showwarning("單項重測","ABORTED Session 不允許重測。")
            return
        if self.session.retest_step_id:
            messagebox.showwarning("單項重測",f"目前已有 {self.session.retest_step_id[:3]} 重測執行中。")
            return

        code=self.vars["retest_code"].get().strip().upper()
        step=STEP_CODE_MAP.get(code)
        if not step:
            messagebox.showerror("單項重測","Step Code 無效。\n請輸入 A01~A05、B01~B04 或 C01~C05。")
            return

        # Eligibility:
        # 1) B04 complete / C01 not started: A01~B04 are immediately re-testable.
        # 2) A01~C05 all complete: every Step is re-testable.
        checkpoint=self.session.phase_ab_checkpoint and not self.session.phase_c_started
        fully_complete=not self.session.final_gate_issues()

        if checkpoint:
            if code[0] not in {"A","B"}:
                messagebox.showwarning("單項重測","目前在 A/B Checkpoint，只允許 A01~A05、B01~B04。")
                return
            if not self.session.steps[step].completed:
                messagebox.showwarning("單項重測",f"{code} 尚未完成第一次測試，不能當作 Retest。")
                return
            allow_incomplete=True
        elif fully_complete:
            allow_incomplete=False
        else:
            messagebox.showwarning(
                "單項重測",
                "目前尚未到可重測的 Checkpoint。\n\n"
                "可重測時機：\n"
                "1. B04 完成、C01 尚未開始；或\n"
                "2. A01~C05 全部完成。"
            )
            return

        # After Phase C / Restore Default, A/B requires explicit environment recovery.
        if fully_complete and self.session.phase_c_started and code[0] in {"A","B"}:
            if not self._confirm_ab_environment_recovery(code, step):
                return

        previous=self.session.steps[step]
        note=self._retest_precondition(code)

        # PASS means the operator has deliberately requested an additional
        # verification. Do not add a redundant Yes/No dialog.
        # FAIL/REVIEW/ERROR retain explicit precondition confirmation.
        if previous.status in {"FAIL","REVIEW","ERROR"}:
            if not self._enter_modal("RETEST_CONFIRM"):
                return
            try:
                confirmed = messagebox.askyesno(
                    "單項重測前置確認",
                    f"{code} — {previous.label}\n\n"
                    f"目前 Final Result：{previous.status}\n"
                    f"目前 Attempt Count：{len(previous.attempts)}\n\n"
                    f"前置條件：\n{note}\n\n"
                    "確認條件已符合並開始單項重測？",
                )
            finally:
                self._leave_modal("RETEST_CONFIRM")
            if not confirmed:
                return
        else:
            self.session.execution.info(
                "RETEST_CONFIRM_SKIPPED code=%s previous_status=%s reason=OPERATOR_EXPLICIT_REQUEST",
                code,
                previous.status,
            )

        try:
            self.session.begin_retest(step,allow_incomplete=allow_incomplete)
        except Exception as exc:
            messagebox.showerror("單項重測",str(exc))
            return

        self.session.execution.info(
            "STEP_JUMP_REQUEST code=%s step=%s checkpoint=%s phase_c_started=%s",
            code,step,checkpoint,self.session.phase_c_started
        )
        self.vars["retest_status"].set(
            f"{code} RETEST 執行中；原結果={previous.status}，完成後只更新此 Step，不會往下一步。"
        )
        self.vars["current"].set(f"RETEST MODE — {code} {previous.label}\n\n{note}")
        self._refresh()
        self._execute_step(step)

    def cancel_step_retest(self):
        if not self.session or not self.session.retest_step_id:
            return
        step=self.session.retest_step_id
        code=step[:3]
        if not self._askyesno_guarded(
            "CANCEL_RETEST",
            "取消單項重測",
            f"確定取消 {code} 重測並恢復重測前的 Final Result？",
        ):
            return
        self._stop_active_workers()
        self.session.cancel_retest("Operator cancelled from Retest UI")
        self.vars["retest_status"].set(f"{code} 重測已取消；原 Final Result 已恢復")
        self.vars["current"].set(f"RETEST CANCELLED — {code}\n\n原測試結果已保留。")
        self._refresh()

    def _finish_retest_ui(self, step):
        path=None
        if self.session.report_saved:
            path=update_fqc_report_after_retest(self.main.base,self.session)
            self.session.report_path=str(path)
            self.session.save()
            verification_path=sync_label_verification_final(self.main.base,self.session)
            record_history(self.main.base,self.session)
            self.session.execution.info(
                "LABEL_VERIFICATION_FINAL_SYNC source=RETEST step=%s final=%s path=%s",
                step,self.session.overall(),verification_path or "NOT_FOUND"
            )
        current=self.session.steps[step]
        attempts=len(current.attempts)
        self.vars["retest_status"].set(
            f"{step[:3]} 重測完成：Final={current.status} / Attempt={attempts}"
            + (f"；Final Report 已同步更新" if path else "")
        )
        self.vars["current"].set(
            f"RETEST COMPLETE — {step[:3]}\n\n"
            f"Final Result：{current.status}\nAttempt Count：{attempts}\n"
            f"Overall：{self.session.overall()}"
        )
        self.session.execution.info("STEP_RETEST_REPORT_SYNC step=%s result=%s overall=%s report=%s",
                                    step,current.status,self.session.overall(),path or "NOT_YET_SAVED")
        if path:
            auto_notice(self.parent.winfo_toplevel(),"Retest Complete",
                        f"{step[:3]} = {current.status}\nFinal Report 已同步更新。")
        if self.session.report_saved:
            self._schedule_auto_next_saved_pass(
                trigger=f"RETEST_COMPLETE_SAVED:{step[:3]}"
            )
        else:
            self._schedule_auto_finalize_if_pass(
                trigger=f"RETEST_COMPLETE:{step[:3]}"
            )

    def _set_step_error(self, step, reason, actual="", evidence=""):
        if self.session and self.session.retest_step_id == step:
            self.session.debug.error(
                "STEP_RETEST_TECHNICAL_ERROR step=%s reason=%s actual=%s evidence=%s",
                step, reason, actual, evidence
            )
            self.session.cancel_retest(f"technical error: {reason}")
            self.vars["retest_status"].set(f"{step[:3]} 重測發生技術錯誤；原 Final Result 已保留")
            self.vars["current"].set(
                f"RETEST ERROR — {step[:3]}\n\n{reason}\n\n原測試結果已恢復。"
            )
            self._refresh()
            return
        self.session.set_step(step, "ERROR", reason=reason, actual=actual, evidence=evidence)
        self._refresh()

    def _set_testing(self, step, reason=""):
        if self._is_aborted():
            return
        self.session.set_step(step, "TESTING", reason=reason)
        self._update_current_text()
        self._refresh()


    def _complete_and_advance(self, step, result, reason="", actual="", evidence=""):
        if self._is_aborted():
            if self.session:
                self.session.debug.warning("LATE_CALLBACK_IGNORED step=%s reason=SESSION_ABORTED",step)
            return

        is_retest=self.session.retest_step_id==step
        self.session.set_step(step,result,reason=reason,actual=actual,evidence=evidence)

        if is_retest:
            self.session.finish_retest()
            self._finish_retest_ui(step)
            self._refresh()
            return

        self.session.advance()

        # V1.0.7: stop after B04 before Restore Default so A/B can be re-tested
        # while the PON / pre-reset environment is still available.
        if step=="B04_USB":
            self.session.phase_ab_checkpoint=True
            self.session.execution.info(
                "PHASE_AB_RETEST_CHECKPOINT_OPEN current_step=%s",
                self.session.current_step_id
            )
            self.session.save()
            self.vars["phase"].set("PHASE A/B — RETEST CHECKPOINT")
            self.vars["current"].set(
                "PHASE A/B COMPLETE — RETEST CHECKPOINT\n\n"
                "目前尚未進入 C01 Restore Default。\n"
                "如需重新測試，可輸入 A01~A05、B01~B04。\n\n"
                "確認不需再重測後，再按「執行 / 繼續目前步驟」進入 PHASE C。"
            )
            self.vars["retest_status"].set("A/B Checkpoint：可重測 A01~A05、B01~B04")
            self._refresh()
            return

        self._update_current_text()
        self._refresh()
        if self.session.current_step_id is None:
            self._schedule_auto_finalize_if_pass(
                trigger=f"NORMAL_STEP_COMPLETE:{step[:3]}"
            )

    # ----- Phase A automation wrappers -----

    def _run_wan_bridge(self):
        """Run A01 through an explicit service result, never ConfigurationTab.busy."""
        step = "A01_PON_TO_BRIDGE"
        self._set_testing(
            step,
            "A01：讀取目前 WAN → Already Target / Apply Once → Read-back 最終判定",
        )

        self._a01_run_seq += 1
        run_id = self._a01_run_seq

        # Credentials were resolved at session creation; FQC mode does not show the
        # engineering high-risk confirmation dialog a second time.
        self._a01_service = WanBridgeFlowService(
            session=self.session,
            router_ip=self.main.vars["ip"].get().strip(),
            protocol=self.main.vars["protocol"].get().strip(),
            username=self.main.vars["user"].get().strip(),
            password=self.main.vars["password"].get(),
            device_id=self.session.device_id,
            timeout=12.0,
        )
        self.session.execution.info("A01_FLOW_SERVICE_START run_id=%s", run_id)
        self.vars["current"].set(
            "A01 PON → Bridge\n\n"
            "正在讀取 WAN 設定；若已是 Bridge VLAN160，將跳過 Apply 並直接 Read-back。"
        )

        threading.Thread(
            target=self._a01_worker,
            args=(run_id, self._a01_service),
            daemon=True,
        ).start()

        # Safety watchdog. This is not the PASS/FAIL source; it only prevents an
        # indefinitely stuck workflow if a transport/thread never returns.
        self.parent.after(60_000, lambda rid=run_id: self._a01_watchdog(rid))

    def _a01_worker(self, run_id, service):
        result = service.execute()
        self.parent.after(
            0,
            lambda rid=run_id, r=result: self._a01_finish(rid, r),
        )

    def _a01_watchdog(self, run_id):
        if self._is_aborted():
            return
        if run_id != self._a01_run_seq or not self.session:
            return
        if self.session.current_step_id != "A01_PON_TO_BRIDGE":
            return
        status = self.session.steps["A01_PON_TO_BRIDGE"].status
        if status not in {"TESTING", "ACTION_REQUIRED"}:
            return

        self._a01_run_seq += 1  # invalidate a late callback
        reason = "WAN_OPERATION_TIMEOUT：A01 超過 60 秒未完成"
        self.session.execution.error("A01_WATCHDOG_TIMEOUT seconds=60")
        self.session.test.info("A01-FINAL ERROR reason=WAN_OPERATION_TIMEOUT")
        self._set_step_error("A01_PON_TO_BRIDGE", reason)
        self.vars["current"].set(
            "A01 執行逾時。請查看本台 Session 的 execution.log / debug.log。"
        )
        self._refresh()
        messagebox.showerror("A01 PON → Bridge", reason)

    def _a01_finish(self, run_id, result):
        if self._is_aborted():
            return
        if run_id != self._a01_run_seq or not self.session:
            # Late result after watchdog/new run: evidence is kept, UI/session result
            # is not overwritten.
            return
        if self.session.current_step_id != "A01_PON_TO_BRIDGE":
            return

        detail = result.reason
        if result.result == "PASS":
            if result.already_target:
                detail = "Already Target；未重複 Apply；Read-back Verified"
            else:
                detail = "Bridge VLAN160 Apply + Read-back Verified"
            self._complete_and_advance(
                "A01_PON_TO_BRIDGE",
                "PASS",
                reason=detail,
                actual=result.actual or "Bridge VLAN 160",
                evidence=result.evidence,
            )
            return

        if result.result == "FAIL":
            self._complete_and_advance(
                "A01_PON_TO_BRIDGE",
                "FAIL",
                reason=result.reason,
                actual=result.actual,
                evidence=result.evidence,
            )
            return

        self._set_step_error(
            "A01_PON_TO_BRIDGE",
            result.reason or "A01 執行錯誤",
            actual=result.actual,
            evidence=result.evidence,
        )
        self.vars["current"].set(
            "A01 發生 ERROR；這代表通訊/程式/環境問題，不直接等同 DUT FAIL。"
        )
        self._refresh()
        messagebox.showerror(
            "A01 PON → Bridge",
            result.reason or "A01 執行錯誤",
        )

    def _run_wlan36(self):
        step = "A02_WLAN_CH36"
        self._set_testing(step, "讀取 WLAN，套用 Channel 36，等待 Recovery 並回讀")
        wlan = self.config.wlan_setting_tab
        wlan.before = None
        wlan.after = None
        wlan.vars["result"].set("Result：WAIT")
        wlan.read_current()
        self.parent.after(500, lambda: self._poll_wlan_read(step))

    def _poll_wlan_read(self, step):
        if self._is_aborted():
            return
        if self.config.busy:
            self.parent.after(500, lambda: self._poll_wlan_read(step))
            return
        wlan = self.config.wlan_setting_tab
        if wlan.before is None:
            self._set_step_error(step, "WLAN 讀取未完成")
            self._refresh()
            return
        wlan.apply_channel36()
        if not self.config.busy and "36" != str(wlan.before.channel_5g):
            self.session.set_step(step, "ACTION_REQUIRED", reason="WLAN Apply 未啟動 / 操作員取消")
            self._refresh()
            return
        self.parent.after(700, lambda: self._poll_wlan_apply(step))

    def _poll_wlan_apply(self, step):
        if self._is_aborted():
            return
        if self.config.busy:
            self.parent.after(700, lambda: self._poll_wlan_apply(step))
            return
        wlan = self.config.wlan_setting_tab
        result = wlan.vars["result"].get()
        if "PASS" in result or (
            wlan.after is not None and wlan.after.channel_5g == 36 and not wlan.last_side_effects
        ):
            self._complete_and_advance(
                step, "PASS", actual="Channel 36",
                evidence=str(wlan.last_run_dir or "")
            )
        elif "FAIL" in result:
            self._complete_and_advance(step, "FAIL", reason=result, evidence=str(wlan.last_run_dir or ""))
        else:
            self._set_step_error(step, f"WLAN 無最終結果：{result}")
            self._refresh()

    def _run_lan(self):
        step = "A03_LAN_PORT"
        self._set_testing(step, "LAN1 → LAN2 → LAN3 → LAN4；換線與即時 Ping 狀態會直接顯示於首頁 Current Action")
        lan = self.config.ethernet_tab
        lan.start_test()
        if not lan.running:
            self.session.set_step(step, "ACTION_REQUIRED", reason="LAN 測試未啟動，請確認設定/提示")
            self._refresh()
            return
        self.parent.after(700, lambda: self._poll_lan(step))

    def _lan_live_status_text(self, lan) -> str:
        """Build production-flow LAN status from the same LAN test engine.

        This intentionally reads the shared EthernetPortTab state instead of
        requiring the operator to switch to Configuration Tool.
        """
        status = lan.vars["status"].get().strip()
        lines = ["A03  LAN Port Test", ""]
        if status:
            lines.append(status)
            lines.append("")

        completed = 0
        for port in ("LAN1", "LAN2", "LAN3", "LAN4"):
            item = lan.results[port]
            state = item.final_result
            if state in {"PASS", "RETEST PASS", "FAIL"}:
                completed += 1

            actual = []
            if item.link and item.link != "WAIT":
                actual.append(item.link)
            if item.actual_speed:
                actual.append(f"{item.actual_speed}Mb")
            if item.duplex:
                actual.append(item.duplex)
            if item.attempt1 is not None:
                actual.append(lan._ping_text(item.attempt1))

            detail = " / ".join(actual)
            row = f"{port}  {state}"
            if detail:
                row += f"  {detail}"
            lines.append(row)

        lines.extend(["", f"測試進度：{completed} / 4"])
        return "\n".join(lines)

    def _poll_lan(self, step):
        if self._is_aborted():
            return
        lan = self.config.ethernet_tab
        if lan.running:
            # V1.0.3: mirror the live LAN engine status directly on the
            # Production Flow page. Cable-change prompts, current port,
            # speed/duplex and Ping result are therefore visible without
            # switching to Configuration Tool.
            self.vars["current"].set(self._lan_live_status_text(lan))
            self.parent.after(350, lambda: self._poll_lan(step))
            return
        overall = lan._overall()
        evidence = str(getattr(lan, "last_run_dir", ""))
        if overall in {"PASS", "RETEST PASS"}:
            self._complete_and_advance(step, "PASS", actual=overall, evidence=evidence)
        elif overall == "FAIL":
            self._complete_and_advance(step, "FAIL", reason="LAN Port Test FAIL", evidence=evidence)
        else:
            self._set_step_error(step, f"LAN Overall={overall}")
            self._refresh()

    def _run_pon_status(self):
        step = "A04_PON_STATUS"
        self._set_testing(step, "讀取 PON Status / OMCI 並判定 Tx Power")
        self.config.pon_status = None
        self.config.read_pon()
        self.parent.after(500, lambda: self._poll_pon(step))

    def _poll_pon(self, step):
        if self._is_aborted():
            return
        if self.config.busy:
            self.parent.after(500, lambda: self._poll_pon(step))
            return
        result = self.config.pon_result.result
        evidence = str(getattr(self.config, "last_pon_run_dir", ""))
        actual = self.config.vars["pon_tx"].get()
        if result == "PASS":
            self._complete_and_advance(step, "PASS", actual=f"Tx={actual}", evidence=evidence)
        elif result == "FAIL":
            self._complete_and_advance(step, "FAIL", reason=self.config.pon_result.reason, actual=f"Tx={actual}", evidence=evidence)
        else:
            self._complete_and_advance(step, "REVIEW", reason=self.config.pon_result.reason, actual=f"Tx={actual}", evidence=evidence)

    # ----- Manual phase -----

    def _manual(self, step, title, instruction, specification="", actual_label=""):
        if self._manual_dialog_active:
            self.session.debug.info(
                "MANUAL_DIALOG_DUPLICATE_BLOCKED step=%s title=%s", step, title
            )
            return

        self.session.set_step(step, "ACTION_REQUIRED", reason=instruction)
        self._refresh()
        self._manual_dialog_active = True
        self.session.execution.info(
            "MANUAL_DIALOG_OPEN step=%s scanner_enter_pass=true", step
        )
        try:
            self.run_btn.configure(state=DISABLED)
        except Exception:
            pass

        try:
            dialog = ManualTestDialog(
                self.parent.winfo_toplevel(),
                title=title,
                instruction=instruction,
                specification=specification,
                actual_label=actual_label,
            )
        finally:
            self._manual_dialog_active = False
            try:
                self.run_btn.configure(state=NORMAL)
            except Exception:
                pass

        if dialog.result is None:
            self.session.execution.info("MANUAL_DIALOG_CANCEL step=%s", step)
            if self.session.retest_step_id == step:
                self.session.cancel_retest("Operator cancelled manual retest")
                self.vars["retest_status"].set(f"{step[:3]} 重測取消；原 Final Result 已保留")
                self._refresh()
            return

        self.session.execution.info(
            "MANUAL_DIALOG_RESULT step=%s result=%s input_mode=button_or_enter",
            step, dialog.result
        )
        self._complete_and_advance(
            step,
            dialog.result,
            reason=dialog.reason,
            actual=dialog.actual,
        )

    def _enter_offline_and_manual(self, step, title, instruction):
        if self.session.connection_state != "INTENTIONAL_OFFLINE":
            ok = self._askyesno_guarded(
                "PHASE_B_OFFLINE",
                "PHASE B — OFFLINE",
                "即將進入 OFFLINE / MANUAL Phase。\n\n"
                "請拔除 PC ↔ DUT 的 RJ-45 網路線。\n"
                "Phase B 期間程式不會將 Router 無法連線判定為 ERROR。\n\n"
                "已拔除 RJ-45 嗎？",
            )
            if not ok:
                if self.session.retest_step_id == step:
                    self.session.cancel_retest("Operator cancelled offline retest precondition")
                    self.vars["retest_status"].set(f"{step[:3]} 重測取消；原 Final Result 已保留")
                    self._refresh()
                return
            self.session.connection_state = "INTENTIONAL_OFFLINE"
            self.session.execution.info("CONNECTION_STATE INTENTIONAL_OFFLINE")
            self.vars["connection"].set("Connection：INTENTIONAL_OFFLINE")
            self.session.save()
        self._manual(step, title, instruction)

    # ----- Phase C -----
    def _restore_default_action(self):
        step = "C01_RESTORE_DEFAULT"
        instruction = "請先確認 PON 光纖已移除，再按住 DUT RESET 鍵 11 秒。"
        self.session.set_step(step, "ACTION_REQUIRED", reason=instruction)
        self.session.execution.info("C01_PRECHECK_OPEN")
        self.vars["current"].set(
            "C01 Restore Default\n\n"
            "前置條件：PON 光纖必須先移除。\n"
            "確認移除後，才可按住 RESET 鍵 11 秒。"
        )
        self._refresh()

        if not self._enter_modal("C01_RESTORE"):
            return
        try:
            dialog = C01RestoreDialog(self.parent.winfo_toplevel())
        finally:
            self._leave_modal("C01_RESTORE")

        if self._is_aborted():
            self.session.debug.warning("C01_DIALOG_RESULT_IGNORED reason=SESSION_ABORTED")
            return

        if dialog.result is None:
            if self.session.retest_step_id == step:
                self.session.cancel_retest("Operator cancelled C01 retest")
                self.vars["retest_status"].set("C01 重測取消；原 Final Result 已保留")
                self._refresh()
                return
            self.session.execution.info(
                "C01_PRECHECK_CANCELLED fiber_confirmed=%s reset_confirmed=%s",
                dialog.fiber_confirmed,
                dialog.reset_confirmed,
            )
            self.session.set_step(
                step,
                "ACTION_REQUIRED",
                reason="C01 尚未完成：請先移除 PON 光纖，再完成 RESET 11 秒。",
            )
            self.vars["current"].set(
                "C01 尚未完成。\n\n"
                "請確認 PON 光纖已移除，再重新執行目前步驟。"
            )
            self._refresh()
            return

        if not dialog.fiber_confirmed or not dialog.reset_confirmed:
            if self.session.retest_step_id == step:
                self.session.cancel_retest("C01 interlock invalid during retest")
                self.vars["retest_status"].set("C01 重測未完成；原 Final Result 已保留")
                self._refresh()
                return
            self.session.debug.error(
                "C01_INTERLOCK_INVALID_STATE fiber_confirmed=%s reset_confirmed=%s",
                dialog.fiber_confirmed,
                dialog.reset_confirmed,
            )
            self.session.set_step(
                step,
                "ERROR",
                reason="C01_INTERLOCK_INVALID_STATE",
            )
            self._refresh()
            messagebox.showerror(
                "C01 Restore Default",
                "C01 前置確認狀態異常，請查看 debug.log。",
            )
            return

        self.session.execution.info("PON_FIBER_REMOVED_CONFIRMED")
        self.session.execution.info("RESET_11SEC_OPERATOR_CONFIRMED")
        self.session.test.info(
            "C01-FINAL PASS fiber_removed=true reset_11sec_confirmed=true"
        )

        self.session.connection_state = "ROUTER_REBOOTING"
        self.vars["connection"].set("Connection：ROUTER_REBOOTING")
        self._complete_and_advance(
            step,
            "PASS",
            reason="PON Fiber Removed → Reset 11 sec → Operator Confirmed",
            actual="PON removed / RESET 11 sec",
            evidence="Operator interlock confirmed",
        )

    def _rj45_lan1_action(self):
        step = "C02_RJ45_LAN1"
        self.session.set_step(step, "ACTION_REQUIRED", reason="請將 RJ-45 插回 DUT LAN1")
        self._refresh()
        ok = self._askyesno_guarded(
            "C02_RJ45_LAN1",
            "RJ-45 → LAN1",
            "請將 PC RJ-45 網路線插回 DUT LAN1。\n\n已接回 LAN1 嗎？",
        )
        if not ok:
            if self.session.retest_step_id == step:
                self.session.cancel_retest("Operator cancelled C02 retest")
                self.vars["retest_status"].set("C02 重測取消；原 Final Result 已保留")
                self._refresh()
            return
        self.session.connection_state = "WAIT_ROUTER_READY"
        self.vars["connection"].set("Connection：WAIT_ROUTER_READY")
        self.session.execution.info("RJ45_LAN1_OPERATOR_CONFIRMED")
        self._complete_and_advance(step, "PASS", actual="LAN1 connected")

    def _start_router_ready(self):
        if self.router_ready_running:
            return
        step = "C03_ROUTER_READY"
        self.router_ready_running = True
        self._set_testing(step, "Restore Default 後先等待 90 秒，再建立全新 Router Session")
        generation = self._session_generation
        threading.Thread(target=self._router_ready_worker, args=(generation,), daemon=True).start()

    def _router_ready_worker(self, generation):
        step = "C03_ROUTER_READY"
        try:
            self.session.execution.info("ROUTER_BOOT_QUIET_WAIT_START seconds=90")
            for remaining in range(90, 0, -1):
                if not self._generation_valid(generation):
                    return
                self.parent.after(
                    0,
                    lambda r=remaining: self.vars["current"].set(
                        f"Restore Default 啟動中：{r} 秒後開始 Router Ready 檢查。"
                    ),
                )
                time.sleep(1)
            self.session.execution.info("ROUTER_BOOT_QUIET_WAIT_COMPLETE")

            deadline = time.monotonic() + 90
            attempt = 0
            last_error = ""
            while time.monotonic() < deadline:
                if not self._generation_valid(generation):
                    return
                attempt += 1
                client = None
                try:
                    self.parent.after(
                        0,
                        lambda a=attempt: self.vars["current"].set(
                            f"Router Ready Probe #{a}：New Session → Login → status.asp..."
                        ),
                    )
                    client = RouterClient(
                        self.main.vars["ip"].get().strip(),
                        protocol=self.main.vars["protocol"].get().strip(),
                        timeout=12,
                        verify_tls=False,
                        debug=self.session.debug.debug,
                    )
                    client.login(
                        self.main.vars["user"].get().strip(),
                        self.main.vars["password"].get(),
                    )
                    status, _ = client.fetch_status()
                    web_sn = (status.system.get("Serial Number", "") or "").strip().upper()
                    if web_sn != self.session.device_id:
                        raise ValueError(
                            f"Reset 後 Web S/N 不一致：Expected={self.session.device_id} Actual={web_sn}"
                        )
                    self.main.status = status
                    self.session.connection_state = "ROUTER_ONLINE"
                    self.parent.after(
                        0,
                        lambda: self._router_ready_success(attempt, web_sn),
                    )
                    return
                except Exception as exc:
                    last_error = str(exc)
                    self.session.debug.warning(
                        "ROUTER_READY_RETRY attempt=%s type=%s error=%s",
                        attempt, type(exc).__name__, exc
                    )
                    time.sleep(5)
                finally:
                    if client:
                        client.close()

            raise TimeoutError(f"Router Ready 超時；最後錯誤：{last_error}")
        except Exception as exc:
            self.session.debug.error("%s\n%s", exc, traceback.format_exc())
            self.parent.after(0, lambda message=str(exc): self._router_ready_fail(message))
        finally:
            self.router_ready_running = False

    def _router_ready_success(self, attempt, web_sn):
        if self._is_aborted():
            return
        self.vars["connection"].set("Connection：ROUTER_ONLINE")
        self._complete_and_advance(
            "C03_ROUTER_READY",
            "PASS",
            actual=f"Ready / attempt={attempt} / S/N={web_sn}",
        )

    def _router_ready_fail(self, message):
        if self._is_aborted():
            return
        self._set_step_error("C03_ROUTER_READY", message)
        self._refresh()
        messagebox.showerror("Router Ready", message)

    def _label_check(self):
        step = "C04_LABEL_CHECK"
        if not self.label_workspace_opened:
            self.session.set_step(
                step,
                "ACTION_REQUIRED",
                reason="已切換到 Label Verification Tool；等待完整 PASS/FAIL 結果。",
            )
            self.label_workspace_opened = True
            # Force a fresh C04 comparison. Previous Verification rows must not
            # satisfy a new normal/retest C04 attempt.
            self.main.rows = []
            try:
                self.main.overall_label.configure(text="等待比對")
            except Exception:
                pass
            self.session.execution.info(
                "C04_VERIFICATION_WORKSPACE_OPEN retest=%s stale_rows_cleared=true",
                self.session.retest_step_id == step,
            )
            self.main.fetch_web()
            self.main.main_nb.select(self.main.verify_page)
            self._refresh()
            messagebox.showinfo(
                "Label Check",
                "請在 Verification Tool 完成 Label 擷取與比對。\n\n"
                "PASS / FAIL：會自動同步並完成 C04。\n"
                "REVIEW（資料尚未完整）：C04 會保持等待，不會進入 C05；"
                "補齊資料後再次按「立即執行比對」即可。",
            )
            return

        # If the operator manually presses Execute again while C04 is already open,
        # consume the newest Verification result when available.
        if self.main.rows:
            self.on_verification_result(overall_result(self.main.rows))
            return

        messagebox.showwarning("Label Check", "尚未取得 Label 比對結果，請先在 Verification Tool 完成比對。")

    def _wan_default_check(self):
        step = "C05_WAN_DEFAULT"
        result = self.main.wan_check.result
        reason = self.main.wan_check.reason
        actual = (
            f"Expected={self.main.wan_check.expected_count}, "
            f"Actual={self.main.wan_check.actual_count}"
        )
        if result == "PASS":
            final = "PASS"
        elif result == "FAIL":
            final = "FAIL"
        else:
            final = "REVIEW"
        self._complete_and_advance(step, final, reason=reason, actual=actual)

    # ----- Final -----
    def _final_gate_message(self, issues):
        lines = ["以下必測項尚未完成，不能輸出正式 Final Report：", ""]
        for item in issues:
            step_code = item["step_id"].split("_", 1)[0]
            lines.append(
                f"{step_code} {item['label']} / Status={item['status']}"
            )
        lines.append("")
        lines.append("請回到未完成測項後再執行 Final。")
        return "\n".join(lines)


    def _auto_finalize_eligible(self):
        if not self.session or self._is_aborted():
            return False
        if self._modal_active or self._manual_dialog_active:
            return False
        if self.session.retest_step_id:
            return False
        if self.session.current_step_id is not None:
            return False
        if self.session.report_saved:
            return False
        if self.session.final_gate_issues():
            return False
        return self.session.overall()=="PASS"

    def _schedule_auto_finalize_if_pass(self, trigger):
        if not self._auto_finalize_eligible():
            return False
        if self._auto_finalize_pending:
            self.session.debug.info(
                "AUTO_FINALIZE_DUPLICATE_SCHEDULE_BLOCKED trigger=%s generation=%s",
                trigger,self._auto_finalize_generation
            )
            return True

        self._auto_finalize_pending=True
        self._auto_finalize_generation += 1
        generation=self._auto_finalize_generation
        session_generation=self._session_generation
        device_id=self.session.device_id
        self.session.execution.info(
            "AUTO_FINALIZE_SCHEDULED trigger=%s generation=%s session_generation=%s device=%s",
            trigger,generation,session_generation,device_id
        )
        self.vars["phase"].set("FINAL — AUTO PASS")
        self.vars["current"].set(
            "OVERALL PASS\n\n"
            "正在自動執行 Final Gate 與儲存 FQC Final Report...\n"
            "報告確認儲存成功後，程式將自動準備下一台。"
        )
        self._refresh()
        self.parent.after(
            100,
            lambda: self._run_auto_finalize(generation,session_generation,device_id)
        )
        return True

    def _run_auto_finalize(self, generation, session_generation, device_id):
        if generation != self._auto_finalize_generation:
            return
        if session_generation != self._session_generation:
            return
        if not self.session or self.session.device_id != device_id:
            return

        if not self._auto_finalize_eligible():
            self._auto_finalize_pending=False
            if self.session:
                self.session.execution.warning(
                    "AUTO_FINALIZE_CANCELLED reason=ELIGIBILITY_CHANGED overall=%s current=%s report_saved=%s",
                    self.session.overall(),self.session.current_step_id,self.session.report_saved
                )
            self._refresh()
            return

        self.session.execution.info("AUTO_FINALIZE_START device=%s overall=%s",device_id,self.session.overall())
        path=self.finish_session(auto_mode=True)
        if not path:
            self._auto_finalize_pending=False
            if self.session:
                self.session.execution.error("AUTO_NEXT_DUT_BLOCKED reason=FINAL_REPORT_NOT_SAVED device=%s",device_id)
                self.vars["phase"].set("FINAL — SAVE ERROR")
                self.vars["current"].set(
                    "OVERALL PASS，但 Final Report 儲存失敗。\n\n"
                    "為避免遺失測試資料，程式已停止自動換下一台。\n"
                    "請處理儲存問題後再重新執行「完成 FQC / 儲存 Final Report」。"
                )
                self._refresh()
            return

        if not self.session or not self.session.report_saved or not self.session.report_path:
            self._auto_finalize_pending=False
            if self.session:
                self.session.debug.error(
                    "AUTO_NEXT_DUT_BLOCKED reason=REPORT_SAVED_FLAG_INVALID path=%s",
                    getattr(self.session,"report_path","")
                )
                self._refresh()
            return

        saved_path=self.session.report_path
        saved_sn=self.session.device_id
        self.session.execution.info("AUTO_FINALIZE_REPORT_CONFIRMED device=%s path=%s",saved_sn,saved_path)
        self.vars["current"].set(
            f"PASS — Final Report 已儲存\n\n"
            f"S/N：{saved_sn}\n"
            f"Report：{saved_path}\n\n"
            "準備下一台..."
        )
        self._refresh()
        self.parent.after(
            1200,
            lambda: self._auto_start_next_dut(generation,session_generation,saved_sn)
        )

    def _schedule_auto_next_saved_pass(self, trigger):
        if not self.session or self._is_aborted():
            return False
        if self._auto_finalize_pending:
            return True
        if self._modal_active or self._manual_dialog_active or self.session.retest_step_id:
            return False
        if self.session.current_step_id is not None:
            return False
        if not self.session.report_saved or not self.session.report_path:
            return False
        if self.session.overall()!="PASS":
            return False

        self._auto_finalize_pending=True
        self._auto_finalize_generation += 1
        generation=self._auto_finalize_generation
        session_generation=self._session_generation
        device_id=self.session.device_id
        self.session.execution.info(
            "AUTO_NEXT_SAVED_PASS_SCHEDULED trigger=%s generation=%s device=%s report=%s",
            trigger,generation,device_id,self.session.report_path
        )
        self.vars["phase"].set("FINAL — AUTO PASS")
        self.vars["current"].set(
            f"OVERALL PASS\n\n"
            f"Final Report 已同步更新：{self.session.report_path}\n"
            "準備下一台..."
        )
        self._refresh()
        self.parent.after(
            1200,
            lambda: self._auto_start_next_dut(generation,session_generation,device_id)
        )
        return True

    def _auto_start_next_dut(self, generation, session_generation, device_id):
        if generation != self._auto_finalize_generation:
            return
        if session_generation != self._session_generation:
            return
        if not self.session or self.session.device_id != device_id:
            return
        if not self.session.report_saved:
            self._auto_finalize_pending=False
            self.session.execution.error("AUTO_NEXT_DUT_BLOCKED reason=REPORT_NOT_SAVED_AT_RESET device=%s",device_id)
            self._refresh()
            return

        self.session.execution.info("AUTO_NEXT_DUT_START device=%s",device_id)
        self.start_next_dut(confirm=False, source="AUTO_PASS")

    def finish_session(self, auto_mode=False):
        if not self.session:
            return None

        if self.session.report_saved:
            self.next_btn.configure(state=NORMAL)
            if not auto_mode:
                auto_notice(
                    self.parent.winfo_toplevel(),
                    "FQC Final Report",
                    f"本台 Final Report 已儲存：\n{self.session.report_path}",
                )
            return self.session.report_path or None

        issues=self.session.final_gate_issues()
        self.session.execution.info(
            "FQC_FINAL_GATE_CHECK issue_count=%s issues=%s auto_mode=%s",
            len(issues),issues,auto_mode
        )
        if issues:
            if auto_mode:
                self.session.execution.error(
                    "AUTO_FINALIZE_BLOCKED reason=FINAL_GATE issue_count=%s issues=%s",
                    len(issues),issues
                )
            else:
                messagebox.showwarning("Final Gate：尚有未完成測項",self._final_gate_message(issues))
            return None

        try:
            if auto_mode and self.session.overall()!="PASS":
                self.session.execution.warning(
                    "AUTO_FINALIZE_BLOCKED reason=OVERALL_NOT_PASS overall=%s",
                    self.session.overall()
                )
                return None

            self.session.finish()
            path=append_fqc_report(self.main.base,self.session)
            self.session.mark_report_saved(path)
            verification_path=sync_label_verification_final(self.main.base,self.session)
            identity_history_path=record_history(self.main.base,self.session)
            self.session.execution.info(
                "LINKED_REPORT_SYNC final=%s verification=%s identity_history=%s",
                self.session.overall(),
                verification_path or "NOT_FOUND",
                identity_history_path,
            )

            if not self.session.report_saved or not self.session.report_path:
                raise RuntimeError("Final Report 儲存後狀態驗證失敗")

            self.next_btn.configure(state=NORMAL)
            self.finish_btn.configure(state=DISABLED)
            self._refresh()
            self.session.execution.info(
                "FINAL_REPORT_SAVE_CONFIRMED path=%s auto_mode=%s status=%s overall=%s",
                path,auto_mode,self.session.session_status,self.session.overall()
            )
            if not auto_mode:
                auto_notice(
                    self.parent.winfo_toplevel(),
                    "FQC Final Report",
                    f"Session Status：{self.session.session_status}\n"
                    f"Overall：{self.session.overall()}\n"
                    f"已儲存：{path}",
                )
            return str(path)
        except Exception as exc:
            self.session.debug.error(
                "FINAL_REPORT_SAVE_ERROR type=%s error=%s\n%s",
                type(exc).__name__,exc,traceback.format_exc()
            )
            self.session.execution.error(
                "FINAL_REPORT_SAVE_ERROR type=%s error=%s auto_mode=%s",
                type(exc).__name__,exc,auto_mode
            )
            messagebox.showerror("Final Report",f"報告儲存失敗：{exc}")
            return None

    def start_next_dut(self, confirm=True, source="MANUAL"):
        if not self.session:
            return False
        if not self.session.report_saved and self.session.session_status!="ABORTED":
            messagebox.showwarning("開始下一台","本台 Final Report 尚未成功儲存，不能開始下一台。")
            return False

        if confirm:
            if not self._askyesno_guarded(
                "START_NEXT_DUT",
                "開始下一台",
                f"上一台：{self.session.device_id}\n"
                f"Session Status：{self.session.session_status}\n"
                f"Overall：{self.session.overall()}\n\n"
                "確定清除本台畫面資料並開始下一台嗎？",
            ):
                return False

        previous=self.session
        previous.execution.info(
            "NEXT_DUT_REQUEST source=%s report_saved=%s report_path=%s",
            source,previous.report_saved,previous.report_path
        )
        self.last_completed_sn=previous.device_id
        self.last_completed_status=previous.overall()
        self.last_completed_time=(
            previous.end_time.strftime("%Y-%m-%d %H:%M:%S")
            if previous.end_time else ""
        )
        previous.execution.info("PREVIOUS_SESSION_CLOSED next_dut_ready=true source=%s",source)

        self.main.new_record()
        try:
            self.config.reset_for_next_dut()
        except Exception as exc:
            previous.debug.warning(
                "NEXT_DUT_CONFIG_RESET_WARNING type=%s error=%s",
                type(exc).__name__,exc
            )

        self.session=None
        self._session_generation+=1
        self._abort_requested=False
        self.router_ready_running=False
        self.label_workspace_opened=False
        self._a01_run_seq+=1
        self._a01_service=None
        self._auto_finalize_pending=False

        self.vars["session"].set("尚未建立 FQC Session")
        self.vars["current"].set(
            "READY FOR NEXT DUT\n\n"
            f"上一台 {self.last_completed_sn} 已完成並儲存報告。\n"
            "請掃描下一台 S/N。"
        )
        self.vars["overall"].set("Overall：WAIT")
        self.vars["connection"].set("Connection：ROUTER_ONLINE")
        self.vars["phase"].set("PHASE A — ONLINE / AUTOMATION")
        self.vars["retest_code"].set("")
        self.vars["retest_status"].set("單項重測：A01~C05 全部完成後可使用")
        self.next_btn.configure(state=DISABLED)
        self.finish_btn.configure(state=NORMAL)
        self._refresh()
        self.main.main_nb.select(self.main.fqc_page)
        self.sn_entry.focus_force()

        previous.execution.info(
            "NEXT_DUT_READY source=%s previous_sn=%s focus=DUT_SN",
            source,self.last_completed_sn
        )
        return True

    def _is_aborted(self):
        return bool(self._abort_requested or (self.session and self.session.session_status == "ABORTED"))

    def _generation_valid(self, generation):
        return bool(self.session and not self._is_aborted() and generation == self._session_generation)

    def _stop_active_workers(self):
        if not self.session:
            return
        self.session.execution.warning("FQC_ABORT_REQUEST current_step=%s generation_before=%s", self.session.current_step_id, self._session_generation)
        self._abort_requested = True
        old = self._session_generation
        self._session_generation += 1
        self._a01_run_seq += 1
        self._a01_service = None
        try:
            lan = self.config.ethernet_tab
            if getattr(lan, "running", False):
                self.session.execution.warning("LAN_STOP_REQUEST")
                lan.stop_test()
        except Exception as exc:
            self.session.debug.warning("ABORT_LAN_STOP_WARNING type=%s error=%s", type(exc).__name__, exc)
        self.router_ready_running = False
        self.session.execution.warning("SESSION_GENERATION_INVALIDATED old=%s new=%s", old, self._session_generation)

    def abort_session(self):
        if not self.session:
            return
        if self.session.session_status == "ABORTED":
            return
        if not self._askyesno_guarded(
            "ABORT_FQC",
            "中止 FQC",
            "確定中止目前 DUT FQC Session？",
        ):
            return
        self._stop_active_workers()
        self.session.abort("Operator aborted FQC")
        self.next_btn.configure(state=NORMAL)
        self.finish_btn.configure(state=DISABLED)
        self.vars["phase"].set("ABORTED")
        self.vars["current"].set(
            "本台 FQC 已中止（ABORTED）。\n\n"
            "所有後續流程已停止；Abort Record 與 execution/test/debug log 已保留。\n"
            "請按「開始下一台」建立新的 FQC Session。"
        )
        self.session.execution.info("NEXT_DUT_ENABLED after_abort=true")
        self._refresh()

    def _phase_for(self, step):
        return step[0] if step else "C"

    def _update_current_text(self):
        if not self.session:
            return
        step = self.session.current_step_id
        if step is None:
            if self.session.overall()=="PASS" and not self.session.report_saved:
                self.vars["current"].set(
                    "全部流程步驟已完成，Overall PASS。\n"
                    "程式將自動執行 Final Gate、儲存 Final Report 並準備下一台。"
                )
            else:
                self.vars["current"].set(
                    "全部流程步驟已到達終點。\n"
                    "FAIL / REVIEW / ERROR 不會自動換台，可使用 Step Jump 重測或人工處理。"
                )
            self.vars["phase"].set("FINAL")
            return

        if step=="C01_RESTORE_DEFAULT" and self.session.phase_ab_checkpoint:
            self.vars["phase"].set("PHASE A/B — RETEST CHECKPOINT")
            self.vars["current"].set(
                "PHASE A/B COMPLETE — RETEST CHECKPOINT\n\n"
                "A01~B04 已完成，C01 尚未開始。\n"
                "如有 FAIL、REVIEW、輸入錯誤或想重新確認，可直接輸入 Step Code 重測。\n"
                "完成 A/B Review 後，再按「執行 / 繼續目前步驟」進入 Phase C。"
            )
            return

        phase = self._phase_for(step)
        self.vars["phase"].set(PHASE_MAP[phase])
        instructions = {
            "A01_PON_TO_BRIDGE": "自動：讀取 Factory WAN → Bridge VLAN 160 → Read-back。",
            "A02_WLAN_CH36": "自動：5G Channel → 36；Apply 後使用 Recovery / Read-back。",
            "A03_LAN_PORT": "自動 + 換線：依提示依序測 LAN1~LAN4。",
            "A04_PON_STATUS": "自動：PON Status、Tx Power、OMCI。",
            "A05_PON_THROUGHPUT": "人工：確認 PON Throughput > 1.5Gbps。",
            "B01_WPS_BUTTON": "進入 Offline Phase：先拔 RJ-45，再做 WPS & Button。",
            "B02_WLAN_PING": "人工：RJ-45 維持拔除，以 WLAN 路徑執行 Ping。",
            "B03_FXS": "人工：執行 FXS Check。",
            "B04_USB": "人工：執行 USB Check。",
            "C01_RESTORE_DEFAULT": "人工：先移除 PON 光纖，再按住 RESET 11 秒。",
            "C02_RJ45_LAN1": "人工：將 PC RJ-45 插回 DUT LAN1。",
            "C03_ROUTER_READY": "自動：先安靜等待 90 秒，再建立新 Session 檢查 Router Ready。",
            "C04_LABEL_CHECK": "Reset 後重新取得 Web GUI 資訊，再執行 Label ↔ Web GUI 比對。",
            "C05_WAN_DEFAULT": "使用 Reset 後新取得的 Web GUI WAN 資料驗證 Factory Default。",
        }
        self.vars["current"].set(f"{step}  {STEP_LABELS[step]}\n\n{instructions[step]}")

    def _refresh(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        if self.session:
            for step_id in STEP_ORDER:
                x = self.session.steps[step_id]
                phase = step_id[0]
                self.tree.insert(
                    "",
                    END,
                    values=(phase, step_id[:3], x.label, x.status, x.actual, x.reason),
                    tags=(x.status,),
                )
            overall = self.session.overall()
            self.vars["overall"].set(f"Overall：{overall}")
            style = {
                "PASS": SUCCESS,
                "FAIL": DANGER,
                "ERROR": DANGER,
                "REVIEW": WARNING,
                "TESTING": INFO,
                "ABORTED": DANGER,
            }.get(overall, SECONDARY)
            self.overall_label.configure(bootstyle=style)
            self.vars["connection"].set(f"Connection：{self.session.connection_state}")
            self._update_identity_display()

            if self._auto_finalize_pending:
                self.run_btn.configure(state=DISABLED)
                self.retest_btn.configure(state=DISABLED)
                self.retest_cancel_btn.configure(state=DISABLED)
                self.next_btn.configure(state=DISABLED)
                self.finish_btn.configure(state=DISABLED)
            elif self._modal_active:
                self.run_btn.configure(state=DISABLED)
                self.retest_btn.configure(state=DISABLED)
                self.retest_cancel_btn.configure(state=DISABLED)
                self.next_btn.configure(state=DISABLED)
                self.finish_btn.configure(state=DISABLED)
            elif self.session.retest_step_id:
                self.run_btn.configure(state=NORMAL)
                self.retest_btn.configure(state=DISABLED)
                self.retest_cancel_btn.configure(state=NORMAL)
                self.next_btn.configure(state=DISABLED)
                self.finish_btn.configure(state=DISABLED)
            else:
                self.run_btn.configure(state=NORMAL)
                can_retest = self._retest_allowed_now()
                self.retest_btn.configure(state=NORMAL if can_retest else DISABLED)
                self.retest_cancel_btn.configure(state=DISABLED)
                self.next_btn.configure(
                    state=NORMAL if (self.session.report_saved or self.session.session_status == "ABORTED") else DISABLED
                )
                self.finish_btn.configure(
                    state=NORMAL if (not self.session.report_saved and self.session.session_status != "ABORTED") else DISABLED
                )
        else:
            self._update_identity_display()
            self.retest_btn.configure(state=DISABLED)
            self.retest_cancel_btn.configure(state=DISABLED)
            for step_id in STEP_ORDER:
                self.tree.insert(
                    "",
                    END,
                    values=(step_id[0], step_id[:3], STEP_LABELS[step_id], "WAIT", "", ""),
                    tags=("WAIT",),
                )
