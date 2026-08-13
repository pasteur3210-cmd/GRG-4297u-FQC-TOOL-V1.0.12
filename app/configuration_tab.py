from __future__ import annotations

import json
import threading
import traceback
from datetime import datetime
from pathlib import Path

import ttkbootstrap as tb
from ttkbootstrap.constants import *
from tkinter import filedialog, messagebox

from router_oqc.client import RouterClient
from router_oqc.omci_parser import OmciInformation
from router_oqc.wan_config_client import read_wan, apply_bridge_vlan160
from .password_database import PasswordDatabase, validate_serial
from .configuration_profiles import BRIDGE_VLAN160, FACTORY_PRECHECK, compare_config
from .configuration_reporting import save_json, append_config_report
from .pon_check import PonTxCheckResult, evaluate_tx_power, validate_limits
from .pon_reporting import append_pon_report
from .logging_manager import RunLogger
from .ethernet_port_tab import EthernetPortTab
from .wlan_setting_tab import WlanSettingTab
from .notifications import auto_notice
from .identity_guard import validate_profile, display_mac


class ConfigurationTab:
    def __init__(self, parent, base: Path, settings):
        self.parent = parent
        self.base = base
        self.settings = settings
        self.db = PasswordDatabase()
        self.busy = False
        self.before = None
        self.after = None
        self.password = ""
        self.device_id = ""
        self.current_html = ""
        self.pon_status = None
        self.pon_result = PonTxCheckResult()
        self.omci_information = OmciInformation()
        self.last_wan_run_dir = None
        self.last_pon_run_dir = None

        keys = [
            "db", "sn", "ip", "protocol", "user", "status",
            "interface", "mode", "vlan", "priority", "mvid", "bridge",
            "admin", "ctype", "ipproto", "mtu", "result",
            "pon_temperature", "pon_voltage", "pon_tx", "pon_rx",
            "pon_bias", "pon_onu", "pon_tx_lower", "pon_tx_upper",
            "pon_result", "pon_status_text",
            "omci_vendor_id", "omci_sw_ver1", "omci_sw_ver2",
            "omci_equipment_id", "omci_hw_version", "omci_record_status",
        ]
        self.vars = {key: tb.StringVar() for key in keys}
        self.vars["db"].set(settings.data["password_database"].get("last_path", ""))
        self.vars["ip"].set("192.168.1.1")
        self.vars["protocol"].set("https")
        self.vars["user"].set("admin")
        pon_cfg = settings.data.get("pon_status", {})
        lower = str(pon_cfg.get("tx_power_lower", "")).strip() or "2"
        upper = str(pon_cfg.get("tx_power_upper", "")).strip() or "4"
        self.vars["pon_tx_lower"].set(lower)
        self.vars["pon_tx_upper"].set(upper)

        identity_cfg = settings.data.get("identity_guard", {})
        self.identity_enabled = tb.BooleanVar(value=bool(identity_cfg.get("enabled", False)))
        self.identity_vars = {
            "sn_start": tb.StringVar(value=str(identity_cfg.get("sn_start", ""))),
            "sn_end": tb.StringVar(value=str(identity_cfg.get("sn_end", ""))),
            "mac_start": tb.StringVar(value=str(identity_cfg.get("mac_start", ""))),
            "mac_end": tb.StringVar(value=str(identity_cfg.get("mac_end", ""))),
            "mac_step": tb.StringVar(value=str(identity_cfg.get("mac_step", 1))),
            "status": tb.StringVar(value="尚未儲存 Identity Guard 設定"),
        }

        self._build()
        self._load_saved_db()

    def _build(self):
        top = tb.Labelframe(self.parent, text="Configuration Tool－WAN / PON / LAN / WLAN 測試與設定", padding=10)
        top.pack(fill=X, padx=8, pady=8)
        for row, (label, key) in enumerate([
            ("Password Database", "db"),
            ("待測物 S/N", "sn"),
            ("Router IP", "ip"),
            ("Protocol", "protocol"),
            ("Username", "user"),
        ]):
            tb.Label(top, text=label).grid(row=row, column=0, sticky=W, pady=4)
            entry = tb.Entry(top, textvariable=self.vars[key], width=55)
            entry.grid(row=row, column=1, sticky=EW, pady=4)
            if key == "db":
                tb.Button(top, text="選擇", command=self.select_db, width=8).grid(row=row, column=2, padx=5)
        top.columnconfigure(1, weight=1)
        tb.Label(top, textvariable=self.vars["status"]).grid(row=5, column=0, columnspan=3, sticky=W, pady=4)

        notebook = tb.Notebook(self.parent)
        notebook.pack(fill=BOTH, expand=True, padx=8, pady=(0, 8))
        wan_page = tb.Frame(notebook)
        pon_page = tb.Frame(notebook)
        lan_page = tb.Frame(notebook)
        wlan_page = tb.Frame(notebook)
        identity_page = tb.Frame(notebook)
        notebook.add(wan_page, text="WAN Mode Setting")
        notebook.add(pon_page, text="PON Status Check")
        notebook.add(lan_page, text="LAN Port Check")
        notebook.add(wlan_page, text="WLAN Setting")
        notebook.add(identity_page, text="S/N & MAC Range")
        self._build_wan_page(wan_page)
        self._build_pon_page(pon_page)
        resource_root = Path(getattr(__import__('sys'), '_MEIPASS', Path(__file__).resolve().parents[1]))
        self.ethernet_tab = EthernetPortTab(lan_page, self, resource_root)
        self.wlan_setting_tab = WlanSettingTab(wlan_page, self)
        self._build_identity_page(identity_page)


    def _identity_profile_from_ui(self):
        try:
            step=int(self.identity_vars["mac_step"].get().strip())
        except Exception:
            step=self.identity_vars["mac_step"].get().strip()
        return {
            "enabled": bool(self.identity_enabled.get()),
            "sn_start": self.identity_vars["sn_start"].get().strip().upper(),
            "sn_end": self.identity_vars["sn_end"].get().strip().upper(),
            "mac_start": display_mac(self.identity_vars["mac_start"].get().strip()),
            "mac_end": display_mac(self.identity_vars["mac_end"].get().strip()),
            "mac_step": step,
        }

    def _build_identity_page(self, page):
        box=tb.Labelframe(
            page,
            text="Production Identity Guard－S/N Range / MAC Range / MAC Step",
            padding=12,
        )
        box.pack(fill=X,padx=10,pady=10)
        tb.Checkbutton(
            box,
            text="Enable Identity Guard",
            variable=self.identity_enabled,
        ).grid(row=0,column=0,columnspan=3,sticky=W,pady=(0,8))

        rows=[
            ("S/N Start","sn_start","例如：2654297UF-AA000001"),
            ("S/N End","sn_end","例如：2654297UF-AA001000"),
            ("MAC Start","mac_start","例如：1C:64:99:AF:B4:01"),
            ("MAC End","mac_end","例如：1C:64:99:AF:F2:80"),
            ("MAC Step","mac_step","正整數，例如：1"),
        ]
        for idx,(label,key,hint) in enumerate(rows,1):
            tb.Label(box,text=label).grid(row=idx,column=0,sticky=W,pady=4)
            tb.Entry(box,textvariable=self.identity_vars[key],width=42).grid(
                row=idx,column=1,sticky=EW,pady=4
            )
            tb.Label(box,text=hint,bootstyle=SECONDARY).grid(
                row=idx,column=2,sticky=W,padx=8,pady=4
            )
        box.columnconfigure(1,weight=1)

        tb.Button(
            box,
            text="儲存 / 驗證 Identity Guard 設定",
            command=self.save_identity_guard,
            bootstyle=SUCCESS,
        ).grid(row=6,column=0,columnspan=2,sticky=EW,pady=(10,4))
        tb.Label(
            box,
            textvariable=self.identity_vars["status"],
            wraplength=1100,
            justify=LEFT,
        ).grid(row=7,column=0,columnspan=3,sticky=W,pady=6)

        note=(
            "正式判定：S/N Range、MAC Range、MAC Step。"
            "Duplicate 僅記錄次數 / INFO，不影響 Overall。"
        )
        tb.Label(box,text=note,bootstyle=INFO).grid(
            row=8,column=0,columnspan=3,sticky=W,pady=(8,0)
        )

    def save_identity_guard(self):
        profile=self._identity_profile_from_ui()
        errors=validate_profile(profile)
        if profile["enabled"] and errors:
            text="設定 FAIL："+"；".join(errors)
            self.identity_vars["status"].set(text)
            self.logs.debug.error("IDENTITY_PROFILE_SAVE_FAIL errors=%s",errors)
            messagebox.showerror("Identity Guard",text)
            return False

        self.settings.data["identity_guard"]=profile
        self.settings.save()
        if profile["enabled"]:
            text=(
                f"ENABLED / S/N {profile['sn_start']} ~ {profile['sn_end']} / "
                f"MAC {profile['mac_start']} ~ {profile['mac_end']} / Step {profile['mac_step']}"
            )
        else:
            text="DISABLED"
        self.identity_vars["status"].set(text)
        self.logs.execution.info(
            "IDENTITY_PROFILE_SAVED enabled=%s sn_start=%s sn_end=%s mac_start=%s mac_end=%s mac_step=%s",
            profile["enabled"],profile["sn_start"],profile["sn_end"],
            profile["mac_start"],profile["mac_end"],profile["mac_step"]
        )
        self.logs.test.info(
            "IDENTITY_PROFILE_VALIDATE result=PASS enabled=%s",
            profile["enabled"]
        )
        auto_notice(self.parent.winfo_toplevel(),"Identity Guard",text)
        return True

    def _build_wan_page(self, page):
        button_bar = tb.Frame(page, padding=8)
        button_bar.pack(fill=X)
        tb.Button(button_bar, text="1. 讀取目前 WAN 設定", command=self.read_current, bootstyle=PRIMARY).pack(side=LEFT, padx=4)
        tb.Button(button_bar, text="2. 預覽修改", command=self.preview, bootstyle=INFO).pack(side=LEFT, padx=4)
        self.apply_btn = tb.Button(button_bar, text="3. 套用 Bridge VLAN 160", command=self.apply, bootstyle=DANGER)
        self.apply_btn.pack(side=LEFT, padx=4)

        body = tb.Frame(page, padding=8)
        body.pack(fill=BOTH, expand=True)
        current = tb.Labelframe(body, text="目前／回讀 WAN 設定", padding=8)
        current.pack(side=LEFT, fill=BOTH, expand=True, padx=(0, 6))
        target = tb.Labelframe(body, text="目標 Profile：Bridge VLAN 160", padding=8)
        target.pack(side=LEFT, fill=BOTH, expand=True)

        fields = [
            ("Interface", "interface"), ("Channel Mode", "mode"), ("VLAN", "vlan"),
            ("802.1p", "priority"), ("Multicast VLAN", "mvid"), ("Bridge Mode", "bridge"),
            ("Admin Status", "admin"), ("Connection Type", "ctype"),
            ("IP Protocol", "ipproto"), ("MTU", "mtu"),
        ]
        for row, (label, key) in enumerate(fields):
            tb.Label(current, text=label).grid(row=row, column=0, sticky=W, pady=5)
            tb.Entry(current, textvariable=self.vars[key], state="readonly", width=30).grid(row=row, column=1, sticky=EW, pady=5)
        target_values = ["nas0_0", "Bridged", "Enabled / VLAN 160", "0", "160",
                         "Transparent Bridging", "Enable", "INTERNET", "IPv4/IPv6", "2000"]
        for row, ((label, _), value) in enumerate(zip(fields, target_values)):
            tb.Label(target, text=label).grid(row=row, column=0, sticky=W, pady=5)
            tb.Label(target, text=value, font=("Microsoft JhengHei", 10, "bold")).grid(row=row, column=1, sticky=W, pady=5)

        tb.Label(page, textvariable=self.vars["result"], font=("Microsoft JhengHei", 16, "bold")).pack(anchor=W, padx=16, pady=6)
        self.logbox = tb.Text(page, height=8, font=("Consolas", 10))
        self.logbox.pack(fill=X, padx=10, pady=(0, 10))


    def _build_pon_page(self, page):
        controls = tb.Labelframe(page, text="PON Status Check（只有 Tx Power 判定）", padding=10)
        controls.pack(fill=X, padx=8, pady=8)
        tb.Button(
            controls,
            text="1. 讀取 PON Status & Version",
            command=self.read_pon,
            bootstyle=PRIMARY,
        ).grid(row=0, column=0, padx=4, pady=4)
        tb.Label(controls, text="Tx Power 下限 (dBm)").grid(
            row=0, column=1, padx=(20, 4), pady=4
        )
        tb.Entry(
            controls,
            textvariable=self.vars["pon_tx_lower"],
            width=12,
        ).grid(row=0, column=2, pady=4)
        tb.Label(controls, text="Tx Power 上限 (dBm)").grid(
            row=0, column=3, padx=(20, 4), pady=4
        )
        tb.Entry(
            controls,
            textvariable=self.vars["pon_tx_upper"],
            width=12,
        ).grid(row=0, column=4, pady=4)
        tb.Button(
            controls,
            text="2. 儲存規格並重新判定",
            command=self.save_pon_spec,
            bootstyle=INFO,
        ).grid(row=0, column=5, padx=8, pady=4)
        tb.Button(
            controls,
            text="3. 儲存 PON 報告與證據",
            command=self.save_pon_result,
            bootstyle=SUCCESS,
        ).grid(row=0, column=6, padx=4, pady=4)
        tb.Label(
            controls,
            textvariable=self.vars["pon_status_text"],
        ).grid(row=1, column=0, columnspan=7, sticky=W, pady=4)
    
        body = tb.Frame(page, padding=(8, 0, 8, 8))
        body.pack(fill=BOTH, expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=2, uniform="pon_omci")
        body.columnconfigure(1, weight=3, uniform="pon_omci")
    
        display = tb.Labelframe(
            body,
            text="PON Status（其他欄位僅記錄）",
            padding=12,
        )
        display.grid(row=0, column=0, sticky=NSEW, padx=(0, 6))
    
        fields = [
            ("Temperature", "pon_temperature"),
            ("Voltage", "pon_voltage"),
            ("Tx Power", "pon_tx"),
            ("Rx Power", "pon_rx"),
            ("Bias Current", "pon_bias"),
            ("ONU State", "pon_onu"),
        ]
        for row, (label, key) in enumerate(fields):
            tb.Label(display, text=label, width=20).grid(
                row=row, column=0, sticky=W, pady=8
            )
            tb.Entry(
                display,
                textvariable=self.vars[key],
                state="readonly",
                width=30,
            ).grid(row=row, column=1, sticky=EW, pady=8)
    
        tb.Separator(display).grid(
            row=6, column=0, columnspan=2, sticky=EW, pady=12
        )
        tb.Label(
            display,
            text="Tx Power Result",
            font=("Microsoft JhengHei", 12, "bold"),
        ).grid(row=7, column=0, sticky=W, pady=8)
        self.pon_result_label = tb.Label(
            display,
            textvariable=self.vars["pon_result"],
            font=("Microsoft JhengHei", 16, "bold"),
        )
        self.pon_result_label.grid(row=7, column=1, sticky=W, pady=8)
        display.columnconfigure(1, weight=1)
    
        version = tb.Labelframe(
            body,
            text="PON Version Check / OMCI Information（僅記錄）",
            padding=12,
        )
        version.grid(row=0, column=1, sticky=NSEW, padx=(6, 0))
    
        version_fields = [
            ("OMCI Vendor ID", "omci_vendor_id"),
            ("OMCI Software Version 1", "omci_sw_ver1"),
            ("OMCI Software Version 2", "omci_sw_ver2"),
            ("OMCI Equipment ID", "omci_equipment_id"),
            ("HW Version", "omci_hw_version"),
            ("OMCI Record Status", "omci_record_status"),
        ]
        for row, (label, key) in enumerate(version_fields):
            tb.Label(version, text=label, width=26).grid(
                row=row, column=0, sticky=W, pady=8
            )
            tb.Entry(
                version,
                textvariable=self.vars[key],
                state="readonly",
                width=42,
            ).grid(row=row, column=1, sticky=EW, pady=8)
        version.columnconfigure(1, weight=1)
    
    def _log(self, message):
        self.logbox.insert(END, message + "\n")
        self.logbox.see(END)

    def select_db(self):
        path = filedialog.askopenfilename(filetypes=[("Excel", "*.xlsx *.xlsm")])
        if path:
            self.vars["db"].set(path)
            self._load_db(path)


    def reset_for_next_dut(self):
        """Clear DUT/session-specific Configuration Tool results.

        Station settings remain: DB path, Router IP, protocol, username,
        PON Tx specification and LAN settings.
        """
        self.busy = False
        self.before = None
        self.after = None
        self.password = ""
        self.device_id = ""
        self.current_html = ""
        self.pon_status = None
        self.pon_result = PonTxCheckResult()
        self.omci_information = OmciInformation()
        self.last_wan_run_dir = None
        self.last_pon_run_dir = None

        clear_keys = [
            "sn", "status", "interface", "mode", "vlan", "priority", "mvid",
            "bridge", "admin", "ctype", "ipproto", "mtu", "result",
            "pon_temperature", "pon_voltage", "pon_tx", "pon_rx", "pon_bias",
            "pon_onu", "pon_result", "pon_status_text",
            "omci_vendor_id", "omci_sw_ver1", "omci_sw_ver2",
            "omci_equipment_id", "omci_hw_version", "omci_record_status",
        ]
        for key in clear_keys:
            if key in self.vars:
                self.vars[key].set("")

        try:
            self.logbox.delete("1.0", END)
        except Exception:
            pass

        try:
            self.ethernet_tab.clear_results(confirm=False)
            self.ethernet_tab.last_run_dir = None
        except Exception:
            pass

        try:
            wlan = self.wlan_setting_tab
            wlan.before = None
            wlan.after = None
            wlan.last_run_dir = None
            wlan.last_side_effects = {}
            wlan.last_apply_response = ""
            for key in (
                "ssid", "before_channel", "band_5g", "width_5g", "power_5g",
                "channel_2g", "after_channel", "side_effect", "status", "result"
            ):
                if key in wlan.vars:
                    wlan.vars[key].set("")
        except Exception:
            pass

    def _load_saved_db(self):
        path = self.vars["db"].get().strip()
        if path:
            self._load_db(path)

    def _load_db(self, path):
        result = self.db.load(path)
        self.vars["status"].set(
            f"DB READY rows={result.total_rows} unique={result.unique_ids}"
            if result.ready else "DB ERROR: " + ";".join(result.errors)
        )

    def _credentials(self):
        path = self.vars["db"].get().strip()
        if self.db.path is None or str(self.db.path) != path:
            self._load_db(path)
        ok, serial, message = validate_serial(
            self.vars["sn"].get(), True,
            int(self.settings.data["sn_validation"].get("expected_length", 18)),
        )
        if not ok:
            raise ValueError(message)
        lookup = self.db.lookup(serial)
        if lookup.result != "PASS":
            raise ValueError(lookup.message)
        self.device_id = serial
        self.password = lookup.password
        return serial

    def _new_client(self, debug):
        return RouterClient(self.vars["ip"].get(), self.vars["protocol"].get(), debug=debug)

    # ----- WAN -----
    def read_current(self):
        if self.busy:
            return
        try:
            self._credentials()
        except Exception as exc:
            messagebox.showerror("Configuration", str(exc))
            return
        self.busy = True
        self.vars["status"].set("登入並讀取 WAN 中...")
        threading.Thread(target=self._read_worker, daemon=True).start()

    def _read_worker(self):
        client = None
        try:
            client = self._new_client(lambda message: None)
            client.login(self.vars["user"].get(), self.password)
            status, _ = client.fetch_status()
            web_serial = (status.system.get("Serial Number", "") or "").strip().upper()
            if web_serial != self.device_id:
                raise ValueError(f"Web S/N 不一致：{web_serial}")
            configs, token, html = read_wan(client)
            self.before = configs[0]
            self.current_html = html
            self.parent.after(0, self._show_current)
        except Exception as exc:
            self.parent.after(0, lambda: messagebox.showerror("讀取失敗", str(exc)))
        finally:
            if client:
                client.close()
            self.busy = False

    def _show_current(self):
        config = self.before
        values = {
            "interface": config.name,
            "mode": config.channel_mode,
            "vlan": f"{'Enabled' if config.vlan else 'Disabled'} / VLAN {config.vid}",
            "priority": config.priority_display,
            "mvid": str(config.mVid),
            "bridge": "Transparent Bridging" if config.brmode == 3 else str(config.brmode),
            "admin": "Enable" if config.enable else "Disable",
            "ctype": "INTERNET" if config.applicationtype == 2 else str(config.applicationtype),
            "ipproto": {1: "IPv4", 2: "IPv6", 3: "IPv4/IPv6"}.get(config.IpProtocol, str(config.IpProtocol)),
            "mtu": str(config.mtu),
        }
        for key, value in values.items():
            self.vars[key].set(value)
        self.vars["status"].set("目前 WAN 設定讀取完成")
        self._log(f"READ PASS interface={config.name} mode={config.channel_mode} vlan={config.vlan}/{config.vid}")

    def preview(self):
        if not self.before:
            messagebox.showwarning("預覽", "請先讀取目前 WAN 設定")
            return
        if compare_config(self.before, FACTORY_PRECHECK):
            messagebox.showerror("前置檢查失敗", "目前不是 Factory PPPoE Default，請先執行 Hardware Reset。")
            return
        messagebox.showinfo("修改預覽", f"{self.before.name} / PPPoE / VLAN Disabled\n→\nnas0_0 / Bridge / VLAN 160 / 802.1p 0 / Multicast VLAN 160")

    def apply(self):
        if self.busy:
            return
        if not self.before:
            messagebox.showwarning("Apply", "請先讀取目前設定")
            return
        if compare_config(self.before, FACTORY_PRECHECK):
            messagebox.showerror("Apply", "目前不是 Factory PPPoE Default，禁止套用。")
            return
        if not messagebox.askyesno("高風險設定確認", "確定將 WAN 修改為 Bridge VLAN 160？\n測試完成後請使用 Hardware Reset 回復。"):
            return
        self.busy = True
        self.apply_btn.configure(state="disabled")
        threading.Thread(target=self._apply_worker, daemon=True).start()

    def _apply_worker(self):
        logger = RunLogger(self.base / "configuration")
        client = None
        try:
            logger.execution.info("CONFIG_START device_id=%s", self.device_id)
            client = self._new_client(logger.debug.debug)
            client.login(self.vars["user"].get(), self.password)
            configs, token, before_html = read_wan(client)
            before = configs[0]
            logger.run_dir.joinpath("before_wan.html").write_text(before_html, encoding="utf-8")
            save_json(logger.run_dir / "before_wan.json", before.to_dict())
            if compare_config(before, FACTORY_PRECHECK):
                raise ValueError("PRECHECK_FAIL_CURRENT_WAN_NOT_FACTORY_DEFAULT")
            result = apply_bridge_vlan160(client, token)
            logger.run_dir.joinpath("apply_response.html").write_text(result.response_text, encoding="utf-8")
            masked = [(key, "***" if key in {"csrftoken"} else value) for key, value in result.payload]
            save_json(logger.run_dir / "apply_payload_masked.json", {"fields": masked, "postSecurityFlag": result.security_flag})
            configs2, _, after_html = read_wan(client)
            after = configs2[0]
            self.after = after
            logger.run_dir.joinpath("after_wan.html").write_text(after_html, encoding="utf-8")
            save_json(logger.run_dir / "after_wan.json", after.to_dict())
            issues = compare_config(after, BRIDGE_VLAN160)
            overall = "PASS" if not issues else "FAIL"
            save_json(logger.run_dir / "configuration_result.json", {
                "device_id": self.device_id, "profile": "Bridge VLAN 160",
                "issues": issues, "overall": overall,
            })
            logger.test.info("T701 Factory Precheck PASS")
            logger.test.info("T706 postSecurityFlag=%s PASS", result.security_flag)
            logger.test.info("T710 Overall %s", overall)
            row = {
                "Time": "", "Device ID": self.device_id, "Router IP": self.vars["ip"].get(),
                "Profile": "Bridge VLAN 160", "Before Interface": before.name,
                "Before Mode": before.channel_mode, "Before VLAN": f"{before.vlan}/{before.vid}",
                "After Interface": after.name, "After Mode": after.channel_mode,
                "After VLAN": f"{after.vlan}/{after.vid}", "802.1p": after.priority_display,
                "Multicast VLAN": after.mVid, "Apply Result": "PASS",
                "Verify Result": overall, "Overall": overall, "Run Folder": str(logger.run_dir),
            }
            report = append_config_report(self.base, row)
            logger.execution.info("REPORT_SAVED %s", report)
            self.parent.after(0, lambda: self._finish(overall, issues, after, logger.run_dir))
        except Exception as exc:
            logger.debug.error("%s\n%s", exc, traceback.format_exc())
            self.parent.after(0, lambda: messagebox.showerror("WAN 設定失敗", str(exc)))
        finally:
            if client:
                client.close()
            self.busy = False
            self.parent.after(0, lambda: self.apply_btn.configure(state="normal"))

    def _finish(self, overall, issues, after, run_dir):
        self.last_wan_run_dir = run_dir
        self.before = after
        self._show_current()
        self.vars["result"].set(f"Configuration Result：{overall}")
        self._log(f"APPLY {overall} run={run_dir}")
        if overall == "PASS":
            auto_notice(self.parent.winfo_toplevel(), "WAN Configuration", "Bridge VLAN 160 設定與回讀驗證 PASS")
        else:
            messagebox.showerror("WAN Configuration", "回讀驗證 FAIL：" + json.dumps(issues, ensure_ascii=False))

    # ----- PON -----
    def read_pon(self):
        if self.busy:
            return
        try:
            self._credentials()
            validate_limits(self.vars["pon_tx_lower"].get(), self.vars["pon_tx_upper"].get())
        except Exception as exc:
            messagebox.showerror("PON Status", str(exc))
            return
        self.busy = True
        self.vars["pon_status_text"].set("登入並讀取 PON Status 中...")
        threading.Thread(target=self._pon_worker, daemon=True).start()

    def _pon_worker(self):
        logger = RunLogger(self.base / "pon_status")
        client = None
        try:
            logger.execution.info("PON_STATUS_TEST_START device_id=%s", self.device_id)
            client = self._new_client(logger.debug.debug)
            client.login(self.vars["user"].get(), self.password)
            status, _ = client.fetch_status()
            web_serial = (status.system.get("Serial Number", "") or "").strip().upper()
            if web_serial != self.device_id:
                raise ValueError(f"Web S/N 不一致：{web_serial}")
            logger.execution.info("PON_STATUS_FETCH_START")
            pon, html = client.fetch_pon_status()
            logger.execution.info("PON_STATUS_FETCH_SUCCESS")
            logger.execution.info("OMCI_INFO_FETCH_START")
            omci, omci_html = client.fetch_omci_information()
            logger.execution.info("OMCI_INFO_FETCH_SUCCESS complete=%s", omci.complete)
            result = evaluate_tx_power(pon, self.vars["pon_tx_lower"].get(), self.vars["pon_tx_upper"].get())
            self.pon_status = pon
            self.pon_result = result
            self.omci_information = omci
            logger.run_dir.joinpath("status_pon.asp.html").write_text(html, encoding="utf-8")
            logger.run_dir.joinpath("omci_info.asp.html").write_text(omci_html, encoding="utf-8")
            save_json(logger.run_dir / "pon_status.json", pon.to_dict())
            save_json(logger.run_dir / "pon_result.json", result.to_dict())
            save_json(logger.run_dir / "omci_information.json", omci.to_dict())
            logger.execution.info(
                "PON_STATUS_FETCH_SUCCESS temperature=%s voltage=%s tx=%s rx=%s bias=%s onu_state=%s",
                pon.temperature_display, pon.voltage_display, pon.tx_power_display,
                pon.rx_power_display, pon.bias_current_display, pon.onu_state,
            )
            logger.test.info("T801 Temperature Record PASS value=%s", pon.temperature_display)
            logger.test.info("T802 Voltage Record PASS value=%s", pon.voltage_display)
            logger.test.info("T803 Tx Power RESULT=%s lower=%s upper=%s actual=%s reason=%s",
                             result.result, result.lower_limit, result.upper_limit, result.actual, result.reason)
            logger.test.info("T804 Rx Power Record PASS value=%s", pon.rx_power_display)
            logger.test.info("T805 Bias Current Record PASS value=%s", pon.bias_current_display)
            logger.test.info("T806 ONU State Record PASS value=%s", pon.onu_state)
            omci_tests = [
                ("T811", "OMCI Vendor ID", omci.vendor_id),
                ("T812", "OMCI Software Version 1", omci.software_version_1),
                ("T813", "OMCI Software Version 2", omci.software_version_2),
                ("T814", "OMCI Equipment ID", omci.equipment_id),
                ("T815", "HW Version", omci.hardware_version),
            ]
            for test_id, field_name, value in omci_tests:
                logger.test.info(
                    "%s %s Parsed %s value=%s",
                    test_id, field_name, "PASS" if value else "REVIEW", value
                )
            self.parent.after(0, lambda: self._show_pon(pon, result, omci, logger.run_dir))
        except Exception as exc:
            logger.debug.error("%s\n%s", exc, traceback.format_exc())
            self.parent.after(0, lambda: messagebox.showerror("PON Status 讀取失敗", str(exc)))
        finally:
            if client:
                client.close()
            self.busy = False

    def _show_pon(self, pon, result, omci, run_dir):
        self.last_pon_run_dir = run_dir
        values = {
            "pon_temperature": pon.temperature_display,
            "pon_voltage": pon.voltage_display,
            "pon_tx": pon.tx_power_display,
            "pon_rx": pon.rx_power_display,
            "pon_bias": pon.bias_current_display,
            "pon_onu": pon.onu_state,
        }
        for key, value in values.items():
            self.vars[key].set(value)
        self.vars["pon_result"].set(f"{result.result} — {result.reason}")
        style = {"PASS": "success", "FAIL": "danger", "REVIEW": "warning"}.get(result.result, "secondary")
        self.pon_result_label.configure(bootstyle=style)
        omci_values = {
            "omci_vendor_id": omci.vendor_id,
            "omci_sw_ver1": omci.software_version_1,
            "omci_sw_ver2": omci.software_version_2,
            "omci_equipment_id": omci.equipment_id,
            "omci_hw_version": omci.hardware_version,
            "omci_record_status": "COMPLETE" if omci.complete else "INCOMPLETE: " + ", ".join(omci.missing_fields),
        }
        for key, value in omci_values.items():
            self.vars[key].set(value)
        self.vars["pon_status_text"].set(f"PON Status & Version 讀取完成；證據資料夾：{run_dir}")

    def save_pon_spec(self, show_notice=True):
        try:
            validate_limits(self.vars["pon_tx_lower"].get(), self.vars["pon_tx_upper"].get())
        except ValueError as exc:
            messagebox.showerror("PON Tx Power 規格", str(exc))
            return
        self.settings.data.setdefault("pon_status", {})["tx_power_lower"] = self.vars["pon_tx_lower"].get().strip()
        self.settings.data.setdefault("pon_status", {})["tx_power_upper"] = self.vars["pon_tx_upper"].get().strip()
        self.settings.save()
        if self.pon_status:
            self.pon_result = evaluate_tx_power(
                self.pon_status, self.vars["pon_tx_lower"].get(), self.vars["pon_tx_upper"].get()
            )
            self.vars["pon_result"].set(f"{self.pon_result.result} — {self.pon_result.reason}")
            style = {"PASS": "success", "FAIL": "danger", "REVIEW": "warning"}.get(self.pon_result.result, "secondary")
            self.pon_result_label.configure(bootstyle=style)
        if show_notice:
            auto_notice(self.parent.winfo_toplevel(), "PON Tx Power 規格", "規格已保存。")

    def save_pon_result(self):
        if self.pon_status is None:
            messagebox.showwarning("PON Report", "請先讀取 PON Status")
            return
        self.save_pon_spec(show_notice=False)
        run_dir = self.base / "pon_status" / "manual_exports" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        run_dir.mkdir(parents=True, exist_ok=True)
        save_json(run_dir / "pon_status.json", self.pon_status.to_dict())
        save_json(run_dir / "pon_result.json", self.pon_result.to_dict())
        save_json(run_dir / "omci_information.json", self.omci_information.to_dict())
        row = {
            "Test Time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "Device ID": self.device_id,
            "Router IP": self.vars["ip"].get(),
            "Temperature": self.pon_status.temperature_display,
            "Voltage": self.pon_status.voltage_display,
            "Tx Power": self.pon_status.tx_power_display,
            "Tx Lower Limit": f"{self.pon_result.lower_limit:.2f}" if self.pon_result.lower_limit is not None else "",
            "Tx Upper Limit": f"{self.pon_result.upper_limit:.2f}" if self.pon_result.upper_limit is not None else "",
            "Tx Result": self.pon_result.result,
            "Tx Detail": self.pon_result.reason,
            "Rx Power": self.pon_status.rx_power_display,
            "Bias Current": self.pon_status.bias_current_display,
            "ONU State": self.pon_status.onu_state,
            "OMCI Vendor ID": self.omci_information.vendor_id,
            "OMCI Software Version 1": self.omci_information.software_version_1,
            "OMCI Software Version 2": self.omci_information.software_version_2,
            "OMCI Equipment ID": self.omci_information.equipment_id,
            "HW Version": self.omci_information.hardware_version,
            "OMCI Record Status": "COMPLETE" if self.omci_information.complete else "INCOMPLETE",
            "Overall": self.pon_result.result,
            "Run Folder": str(run_dir),
        }
        report = append_pon_report(self.base, row)
        auto_notice(self.parent.winfo_toplevel(), "PON Report", f"已儲存：\n{report}")
