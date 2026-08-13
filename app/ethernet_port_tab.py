from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
import threading
import time
import traceback

import ttkbootstrap as tb
from ttkbootstrap.constants import *
from tkinter import messagebox
from .notifications import auto_notice

from .fping_runner import FpingError, PingResult, find_fping, run_fping
from .lan_port_reporting import append_lan_report, save_json
from .logging_manager import RunLogger
from .lan_settings import (
    DEFAULT_LAN_SETTINGS,
    build_lan_runtime_settings,
    migrate_lan_settings,
)


EXPECTED_SPEEDS = {"LAN1": 1000, "LAN2": 1000, "LAN3": 1000, "LAN4": 2500}
PORTS = ["LAN1", "LAN2", "LAN3", "LAN4"]


@dataclass
class PortTestResult:
    port: str
    expected_speed: int
    link: str = "WAIT"
    actual_speed: int | None = None
    duplex: str = ""
    warmup: PingResult | None = None
    attempt1: PingResult | None = None
    attempt2: PingResult | None = None
    final_result: str = "WAIT"
    reason: str = ""

    def to_dict(self) -> dict:
        payload = asdict(self)
        return payload


class EthernetPortTab:
    def __init__(self, parent, owner, resource_root: Path):
        self.parent = parent
        self.owner = owner
        self.resource_root = resource_root
        self.stop_event = threading.Event()
        self.running = False
        self.last_run_dir = None
        self.results = {
            port: PortTestResult(port=port, expected_speed=EXPECTED_SPEEDS[port])
            for port in PORTS
        }

        saved_settings = owner.settings.data.get("lan_port_check", {})
        defaults, added_keys = migrate_lan_settings(saved_settings)
        owner.settings.data["lan_port_check"] = defaults
        if added_keys:
            owner.settings.save()

        self.vars = {
            "ping_ip": tb.StringVar(value=str(defaults.get("ping_ip", "192.168.1.1"))),
            "warmup_count": tb.StringVar(value=str(defaults.get("warmup_count", 5))),
            "formal_count": tb.StringVar(value=str(defaults.get("formal_count", 50))),
            "timeout": tb.StringVar(value=str(defaults.get("timeout", 5))),
            "allowed_loss": tb.StringVar(value=str(defaults.get("allowed_loss", 0))),
            "status": tb.StringVar(value="等待開始"),
            "overall": tb.StringVar(value="Overall：WAIT"),
        }
        self._build()

    def _build(self):
        controls = tb.Labelframe(self.parent, text="LAN Port Check 設定", padding=10)
        controls.pack(fill=X, padx=8, pady=8)

        fields = [
            ("Ping IP", "ping_ip", 18),
            ("Warm-up Count", "warmup_count", 8),
            ("Formal Count", "formal_count", 8),
            ("Timeout", "timeout", 8),
            ("Allowed Loss", "allowed_loss", 8),
        ]
        for col, (label, key, width) in enumerate(fields):
            tb.Label(controls, text=label).grid(row=0, column=col*2, padx=(4, 2), pady=4)
            tb.Entry(controls, textvariable=self.vars[key], width=width).grid(
                row=0, column=col*2+1, padx=(0, 8), pady=4
            )

        buttons = tb.Frame(controls)
        buttons.grid(row=1, column=0, columnspan=10, sticky=W, pady=(8, 2))
        self.start_btn = tb.Button(
            buttons, text="開始完整測試", command=self.start_test, bootstyle=SUCCESS
        )
        self.start_btn.pack(side=LEFT, padx=4)
        self.stop_btn = tb.Button(
            buttons, text="停止測試", command=self.stop_test, bootstyle=DANGER, state=DISABLED
        )
        self.stop_btn.pack(side=LEFT, padx=4)
        tb.Button(
            buttons, text="清除全部結果", command=self.clear_results, bootstyle=SECONDARY
        ).pack(side=LEFT, padx=4)
        tb.Button(
            buttons, text="儲存目前報告", command=self.save_current_report, bootstyle=INFO
        ).pack(side=LEFT, padx=4)

        tb.Label(
            controls,
            text="規格：LAN1~LAN3 = 1000Mb Full；LAN4 = 2500Mb Full；正式 Ping 50 包不得掉包",
        ).grid(row=2, column=0, columnspan=10, sticky=W, pady=4)
        self.status_label = tb.Label(
            controls,
            textvariable=self.vars["status"],
            font=("Microsoft JhengHei", 11, "bold"),
            bootstyle=INFO,
        )
        self.status_label.grid(row=3, column=0, columnspan=10, sticky=W, pady=4)

        table_frame = tb.Labelframe(self.parent, text="LAN Port 執行結果", padding=8)
        table_frame.pack(fill=BOTH, expand=True, padx=8, pady=(0, 8))

        columns = (
            "port", "expected", "link", "actual", "duplex",
            "ping1", "ping2", "result", "reason"
        )
        self.tree = tb.Treeview(table_frame, columns=columns, show="headings", height=8)
        headings = {
            "port": "Port",
            "expected": "Expected",
            "link": "Link",
            "actual": "Actual Speed",
            "duplex": "Duplex",
            "ping1": "Ping #1",
            "ping2": "Ping #2",
            "result": "Result",
            "reason": "Detail",
        }
        widths = {
            "port": 80, "expected": 100, "link": 80, "actual": 110,
            "duplex": 90, "ping1": 130, "ping2": 130, "result": 110, "reason": 330,
        }
        for col in columns:
            self.tree.heading(col, text=headings[col])
            self.tree.column(col, width=widths[col], anchor=CENTER if col != "reason" else W)
        self.tree.pack(fill=BOTH, expand=True)

        self.tree.tag_configure("WAIT", background="#E6E6E6")
        self.tree.tag_configure("TESTING", background="#D9ECFF")
        self.tree.tag_configure("PASS", background="#DDF4DD")
        self.tree.tag_configure("RETEST", background="#FFF2CC")
        self.tree.tag_configure("RETEST PASS", background="#FCE4C6")
        self.tree.tag_configure("FAIL", background="#F8D7DA")
        self.tree.tag_configure("STOPPED", background="#E2E3E5")

        self.overall_label = tb.Label(
            self.parent,
            textvariable=self.vars["overall"],
            font=("Microsoft JhengHei", 18, "bold"),
            bootstyle=SECONDARY,
        )
        self.overall_label.pack(anchor=W, padx=16, pady=(0, 8))
        self._refresh_tree()


    def _settings(self) -> dict:
        gui_values = {
            "ping_ip": self.vars["ping_ip"].get().strip(),
            "warmup_count": self.vars["warmup_count"].get(),
            "formal_count": self.vars["formal_count"].get(),
            "timeout": self.vars["timeout"].get(),
            "allowed_loss": self.vars["allowed_loss"].get(),
        }
        saved = self.owner.settings.data.get("lan_port_check", {})
        return build_lan_runtime_settings(saved, gui_values)

    def _save_settings(self, values: dict) -> None:
        self.owner.settings.data["lan_port_check"] = values
        self.owner.settings.save()


    def start_test(self):
        if self.running or self.owner.busy:
            return
    
        logger = RunLogger(self.owner.base / "lan_port_check")
        logger.execution.info("LAN_SETTINGS_BUILD_START")
        try:
            previous = self.owner.settings.data.get("lan_port_check", {})
            migrated, added_keys = migrate_lan_settings(previous)
            if added_keys:
                logger.execution.info(
                    "LAN_SETTINGS_MIGRATION added_keys=%s",
                    ",".join(added_keys),
                )
                self.owner.settings.data["lan_port_check"] = migrated
                self.owner.settings.save()
    
            settings = self._settings()
            logger.execution.info(
                "LAN_SETTINGS_VALIDATION_PASS keys=%s",
                ",".join(sorted(settings)),
            )
            self.owner._credentials()
            find_fping(self.resource_root)
        except Exception as exc:
            logger.execution.error(
                "LAN_SETTINGS_OR_START_VALIDATION_FAIL error=%s",
                exc,
            )
            logger.debug.error("%s\n%s", exc, traceback.format_exc())
            self._set_status(f"執行錯誤：{exc}", "danger")
            messagebox.showerror("LAN Port Check", str(exc))
            return
    
        self._save_settings(settings)
        self.clear_results(confirm=False)
        self.stop_event.clear()
        self.running = True
        self.owner.busy = True
        self.start_btn.configure(state=DISABLED)
        self.stop_btn.configure(state=NORMAL)
        self._set_status("準備登入 Router...", "info")
        threading.Thread(
            target=self._worker,
            args=(settings, logger),
            daemon=True,
        ).start()

    def stop_test(self):
        if self.running:
            self.stop_event.set()
            self._set_status("停止要求已送出，等待目前步驟結束...", "warning")

    def clear_results(self, confirm=True):
        if self.running:
            messagebox.showwarning("LAN Port Check", "測試執行中，請先停止。")
            return
        if confirm and not messagebox.askyesno("LAN Port Check", "確定清除全部結果？"):
            return
        self.results = {
            port: PortTestResult(port=port, expected_speed=EXPECTED_SPEEDS[port])
            for port in PORTS
        }
        self.vars["overall"].set("Overall：WAIT")
        self.overall_label.configure(bootstyle=SECONDARY)
        self._set_status("等待開始", "info")
        self._refresh_tree()


    def _worker(self, settings: dict, logger):
        client = None
        try:
            logger.execution.info(
                "LAN_PORT_CHECK_START device_id=%s ping_ip=%s",
                self.owner.device_id,
                settings["ping_ip"],
            )
            fping = find_fping(self.resource_root)

            for index, port in enumerate(PORTS):
                if self.stop_event.is_set():
                    raise InterruptedError("使用者停止測試")

                if client:
                    client.close()
                    client = None

                if index > 0:
                    previous = PORTS[index - 1]
                    logger.execution.info(
                        "CABLE_CHANGE_START from=%s to=%s", previous, port
                    )
                    self.parent.after(
                        0,
                        lambda prev=previous, target=port: self._set_status(
                            f"{prev} 已完成；請將 RJ-45 從 {prev} 移到 {target}。等待網路恢復…",
                            "warning",
                        ),
                    )

                client, initial_statuses, initial_html = self._wait_for_target_port(
                    logger, port, settings
                )
                client = self._test_port(
                    client,
                    logger,
                    fping,
                    port,
                    settings,
                    initial_statuses,
                    initial_html,
                )

                logger.execution.info(
                    "PORT_COMPLETE port=%s result=%s",
                    port,
                    self.results[port].final_result,
                )

            overall = self._overall()
            self.parent.after(0, lambda: self._finish(overall, logger.run_dir))

        except InterruptedError as exc:
            logger.execution.warning("LAN_PORT_CHECK_STOPPED %s", exc)
            self.parent.after(0, self._finish_stopped)

        except Exception as exc:
            logger.debug.error("%s\n%s", exc, traceback.format_exc())
            self.parent.after(
                0,
                lambda message=str(exc): self._finish_error(message),
            )

        finally:
            if client:
                client.close()
            self.running = False
            self.owner.busy = False
            self.parent.after(
                0,
                lambda: self.start_btn.configure(state=NORMAL),
            )
            self.parent.after(
                0,
                lambda: self.stop_btn.configure(state=DISABLED),
            )

    def _new_authenticated_client(self, logger):
        client = self.owner._new_client(logger.debug.debug)
        try:
            client.login(
                self.owner.vars["user"].get(),
                self.owner.password,
            )
            web_status, _ = client.fetch_status()
            web_serial = (
                web_status.system.get("Serial Number", "") or ""
            ).strip().upper()
            if web_serial != self.owner.device_id:
                raise ValueError(f"Web S/N 不一致：{web_serial}")
            return client
        except Exception:
            client.close()
            raise

    def _wait_for_target_port(self, logger, port: str, settings: dict):
        deadline = time.monotonic() + settings.get("cable_change_timeout", 120)
        attempt = 0
        last_error = ""
        last_active: list[str] = []

        result = self.results[port]
        result.final_result = "TESTING"
        result.reason = f"等待 {port} Link UP"
        self.parent.after(0, self._refresh_tree)

        while time.monotonic() < deadline:
            if self.stop_event.is_set():
                raise InterruptedError("使用者停止測試")

            attempt += 1
            client = None
            try:
                client = self._new_authenticated_client(logger)
                statuses, html = client.fetch_lan_port_status()
                active_ports = [
                    name
                    for name, state in statuses.items()
                    if state.link == "UP"
                ]
                last_active = active_ports

                if active_ports == [port]:
                    logger.execution.info(
                        "TARGET_PORT_CONNECTED port=%s attempt=%s",
                        port,
                        attempt,
                    )
                    logger.test.info(
                        "T%s TARGET_PORT_DETECTED PASS active=%s",
                        port,
                        active_ports,
                    )
                    return client, statuses, html

                if len(active_ports) > 1:
                    message = (
                        f"偵測到多個 Port UP：{', '.join(active_ports)}；"
                        f"請只保留 {port}"
                    )
                elif active_ports:
                    message = (
                        f"目前連線：{active_ports[0]}；"
                        f"請將 RJ-45 移到 {port}"
                    )
                else:
                    message = f"等待 {port} Link UP"

                result.link = statuses[port].link
                result.actual_speed = statuses[port].speed_mbps
                result.duplex = statuses[port].duplex
                result.reason = message
                self.parent.after(0, self._refresh_tree)
                self.parent.after(
                    0,
                    lambda msg=message: self._set_status(msg, "warning"),
                )
                logger.execution.info(
                    "WAIT_TARGET_PORT port=%s active=%s attempt=%s",
                    port,
                    active_ports,
                    attempt,
                )
                client.close()

            except Exception as exc:
                if client:
                    client.close()
                last_error = str(exc)
                remaining = max(
                    0,
                    int(deadline - time.monotonic()),
                )
                delay = min(
                    settings.get("connection_retry_max_delay", 5.0),
                    settings.get("connection_retry_delay", 1.0)
                    * max(1, min(attempt, 5)),
                )
                result.reason = (
                    f"換線中／Router 暫時無法連線；"
                    f"{delay:.0f} 秒後重試"
                )
                self.parent.after(0, self._refresh_tree)
                self.parent.after(
                    0,
                    lambda p=port, a=attempt, d=delay, r=remaining: self._set_status(
                        f"{p} 換線期間網路中斷屬正常；"
                        f"重試 {a}，{d:.0f} 秒後再連線，"
                        f"剩餘 {r} 秒",
                        "warning",
                    ),
                )
                logger.execution.warning(
                    "CABLE_CHANGE_RETRY port=%s attempt=%s "
                    "delay=%s error=%s",
                    port,
                    attempt,
                    delay,
                    exc,
                )
                logger.debug.debug(
                    "TARGET_PORT_CONNECT_EXCEPTION "
                    "port=%s attempt=%s error_type=%s error=%s",
                    port,
                    attempt,
                    type(exc).__name__,
                    exc,
                )
                self._sleep_interruptible(delay)
                continue

            self._sleep_interruptible(
                settings.get("connection_retry_delay", 1.0)
            )

        raise TimeoutError(
            f"{port} 換線等待逾時："
            f"最後連線Port={last_active or 'NONE'}；"
            f"最後錯誤={last_error or '無'}"
        )

    def _recover_client_for_port(
        self,
        old_client,
        logger,
        port: str,
        settings: dict,
        reason: str,
    ):
        if old_client:
            old_client.close()
        logger.execution.warning(
            "SESSION_RECOVERY_START port=%s reason=%s",
            port,
            reason,
        )
        self.parent.after(
            0,
            lambda p=port: self._set_status(
                f"{p} Router Session 中斷，重新登入中…",
                "warning",
            ),
        )
        client, statuses, html = self._wait_for_target_port(
            logger,
            port,
            settings,
        )
        logger.execution.info(
            "SESSION_RECOVERY_SUCCESS port=%s",
            port,
        )
        return client, statuses, html

    def _sleep_interruptible(self, seconds: float):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.stop_event.is_set():
                raise InterruptedError("使用者停止測試")
            time.sleep(min(0.2, end - time.monotonic()))

    def _test_port(
        self,
        client,
        logger,
        fping: Path,
        port: str,
        settings: dict,
        initial_statuses,
        initial_html: str,
    ):
        expected = EXPECTED_SPEEDS[port]
        result = self.results[port]
        result.final_result = "TESTING"
        result.reason = f"{port} Link 穩定確認中"
        self.parent.after(0, self._refresh_tree)

        stable = 0
        statuses = initial_statuses
        last_html = initial_html

        while stable < settings["link_stable_count"]:
            if self.stop_event.is_set():
                raise InterruptedError("使用者停止測試")

            if stable > 0:
                try:
                    statuses, last_html = client.fetch_lan_port_status()
                except Exception as exc:
                    client, statuses, last_html = self._recover_client_for_port(
                        client,
                        logger,
                        port,
                        settings,
                        str(exc),
                    )
                    stable = 0

            active_ports = [
                name
                for name, state in statuses.items()
                if state.link == "UP"
            ]
            current = statuses[port]

            if active_ports != [port]:
                client, statuses, last_html = self._recover_client_for_port(
                    client,
                    logger,
                    port,
                    settings,
                    f"Active ports changed to {active_ports}",
                )
                stable = 0
                continue

            result.link = current.link
            result.actual_speed = current.speed_mbps
            result.duplex = current.duplex

            if current.speed_mbps != expected:
                result.final_result = "FAIL"
                result.reason = (
                    f"Speed 錯誤：Expected={expected} "
                    f"Actual={current.speed_mbps}"
                )
                logger.test.info(
                    "T%s SPEED FAIL expected=%s actual=%s",
                    port,
                    expected,
                    current.speed_mbps,
                )
                self._save_port_evidence(
                    logger.run_dir,
                    port,
                    last_html,
                    result,
                )
                self.parent.after(0, self._refresh_tree)
                return client

            if current.duplex != "FULL":
                result.final_result = "FAIL"
                result.reason = (
                    f"Duplex 錯誤：Expected=FULL "
                    f"Actual={current.duplex}"
                )
                logger.test.info(
                    "T%s DUPLEX FAIL actual=%s",
                    port,
                    current.duplex,
                )
                self._save_port_evidence(
                    logger.run_dir,
                    port,
                    last_html,
                    result,
                )
                self.parent.after(0, self._refresh_tree)
                return client

            stable += 1
            result.reason = (
                f"Link 穩定確認 "
                f"{stable}/{settings['link_stable_count']}"
            )
            self.parent.after(0, self._refresh_tree)
            self._sleep_interruptible(settings["poll_interval"])

        logger.test.info(
            "T%s LINK PASS speed=%s duplex=%s",
            port,
            result.actual_speed,
            result.duplex,
        )
        self._write_text(
            logger.run_dir / f"{port.lower()}_status.html",
            last_html,
        )

        self.parent.after(
            0,
            lambda p=port: self._set_status(
                f"{p} Link 正常，執行 Warm-up Ping…",
                "info",
            ),
        )
        result.warmup = run_fping(
            fping,
            settings["ping_ip"],
            settings["warmup_count"],
            settings["timeout"],
        )
        self._write_text(
            logger.run_dir / f"{port.lower()}_warmup_ping.txt",
            result.warmup.raw_output,
        )
        logger.test.info(
            "T%s WARMUP parsed=%s sent=%s received=%s lost=%s",
            port,
            result.warmup.parsed,
            result.warmup.sent,
            result.warmup.received,
            result.warmup.lost,
        )

        self.parent.after(
            0,
            lambda p=port: self._set_status(
                f"{p} 正式 Ping #1 執行中…",
                "info",
            ),
        )
        result.attempt1 = run_fping(
            fping,
            settings["ping_ip"],
            settings["formal_count"],
            settings["timeout"],
        )
        self._write_text(
            logger.run_dir / f"{port.lower()}_ping_attempt1.txt",
            result.attempt1.raw_output,
        )
        logger.test.info(
            "T%s PING1 parsed=%s sent=%s received=%s "
            "lost=%s loss_pct=%s",
            port,
            result.attempt1.parsed,
            result.attempt1.sent,
            result.attempt1.received,
            result.attempt1.lost,
            result.attempt1.loss_percent,
        )

        if (
            result.attempt1.parsed
            and result.attempt1.lost <= settings["allowed_loss"]
        ):
            result.final_result = "PASS"
            result.reason = (
                "Link、Speed、Full Duplex、Ping 全部符合"
            )
            self._save_port_evidence(
                logger.run_dir,
                port,
                last_html,
                result,
            )
            self.parent.after(0, self._refresh_tree)
            return client

        result.final_result = "RETEST"
        result.reason = (
            "第一次 Ping 有掉包或輸出無法解析，準備自動複測"
        )
        self.parent.after(0, self._refresh_tree)
        self.parent.after(
            0,
            lambda p=port: self._set_status(
                f"{p} 第一次 Ping 異常，等待後複測…",
                "warning",
            ),
        )
        self._sleep_interruptible(settings["retest_delay"])

        try:
            statuses, second_html = client.fetch_lan_port_status()
        except Exception as exc:
            client, statuses, second_html = self._recover_client_for_port(
                client,
                logger,
                port,
                settings,
                str(exc),
            )

        current = statuses[port]
        if (
            current.link != "UP"
            or current.speed_mbps != expected
            or current.duplex != "FULL"
        ):
            result.final_result = "FAIL"
            result.reason = (
                "複測前 Link／Speed／Duplex 已不符合"
            )
            self._save_port_evidence(
                logger.run_dir,
                port,
                second_html,
                result,
            )
            self.parent.after(0, self._refresh_tree)
            return client

        result.attempt2 = run_fping(
            fping,
            settings["ping_ip"],
            settings["formal_count"],
            settings["timeout"],
        )
        self._write_text(
            logger.run_dir / f"{port.lower()}_ping_attempt2.txt",
            result.attempt2.raw_output,
        )
        logger.test.info(
            "T%s PING2 parsed=%s sent=%s received=%s "
            "lost=%s loss_pct=%s",
            port,
            result.attempt2.parsed,
            result.attempt2.sent,
            result.attempt2.received,
            result.attempt2.lost,
            result.attempt2.loss_percent,
        )

        if (
            result.attempt2.parsed
            and result.attempt2.lost <= settings["allowed_loss"]
        ):
            result.final_result = "RETEST PASS"
            result.reason = (
                "第一次 Ping 異常；第二次 50 包 0 loss"
            )
        else:
            result.final_result = "FAIL"
            result.reason = (
                "兩次正式 Ping 均有掉包或輸出無法解析"
            )

        self._save_port_evidence(
            logger.run_dir,
            port,
            second_html,
            result,
        )
        self.parent.after(0, self._refresh_tree)
        return client

    def _save_port_evidence(self, run_dir: Path, port: str, html: str, result: PortTestResult):
        self._write_text(run_dir / f"{port.lower()}_status.html", html)
        save_json(run_dir / f"{port.lower()}_result.json", result.to_dict())

    @staticmethod
    def _write_text(path: Path, value: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value or "", encoding="utf-8", errors="replace")

    def _overall(self) -> str:
        states = [self.results[port].final_result for port in PORTS]
        if any(state == "FAIL" for state in states):
            return "FAIL"
        if all(state in ("PASS", "RETEST PASS") for state in states):
            return "RETEST PASS" if any(state == "RETEST PASS" for state in states) else "PASS"
        return "REVIEW"

    def _finish(self, overall: str, run_dir: Path):
        self.last_run_dir = run_dir
        save_json(
            run_dir / "lan_port_result.json",
            {
                "device_id": self.owner.device_id,
                "router_ip": self.owner.vars["ip"].get(),
                "overall": overall,
                "ports": {port: result.to_dict() for port, result in self.results.items()},
            },
        )
        report = append_lan_report(self.owner.base, self._report_rows(run_dir))
        self.vars["overall"].set(f"Overall：{overall}")
        self.overall_label.configure(
            bootstyle={"PASS": SUCCESS, "RETEST PASS": WARNING, "FAIL": DANGER}.get(overall, SECONDARY)
        )
        self._set_status(f"LAN Port Check 完成；報告：{report}", "success" if overall == "PASS" else "warning")
        self._refresh_tree()
        auto_notice(self.parent.winfo_toplevel(), "LAN Port Check", f"測試完成：{overall}\n{report}")

    def _finish_stopped(self):
        for result in self.results.values():
            if result.final_result in ("WAIT", "TESTING", "RETEST"):
                result.final_result = "STOPPED"
                result.reason = "使用者停止測試"
        self.vars["overall"].set("Overall：STOPPED")
        self.overall_label.configure(bootstyle=SECONDARY)
        self._set_status("測試已停止", "warning")
        self._refresh_tree()

    def _finish_error(self, message: str):
        self.vars["overall"].set("Overall：ERROR")
        self.overall_label.configure(bootstyle=DANGER)
        self._set_status(f"執行錯誤：{message}", "danger")
        messagebox.showerror("LAN Port Check", message)

    def _report_rows(self, run_dir: Path) -> list[dict]:
        rows = []
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for port in PORTS:
            item = self.results[port]
            rows.append({
                "Test Time": now,
                "Device ID": self.owner.device_id,
                "Router IP": self.owner.vars["ip"].get(),
                "Port": port,
                "Expected Speed": item.expected_speed,
                "Actual Link": item.link,
                "Actual Speed": item.actual_speed or "",
                "Duplex": item.duplex,
                "Warmup Sent": item.warmup.sent if item.warmup else "",
                "Warmup Received": item.warmup.received if item.warmup else "",
                "Warmup Lost": item.warmup.lost if item.warmup else "",
                "Attempt 1 Sent": item.attempt1.sent if item.attempt1 else "",
                "Attempt 1 Received": item.attempt1.received if item.attempt1 else "",
                "Attempt 1 Lost": item.attempt1.lost if item.attempt1 else "",
                "Attempt 1 Loss %": item.attempt1.loss_percent if item.attempt1 else "",
                "Attempt 2 Sent": item.attempt2.sent if item.attempt2 else "",
                "Attempt 2 Received": item.attempt2.received if item.attempt2 else "",
                "Attempt 2 Lost": item.attempt2.lost if item.attempt2 else "",
                "Attempt 2 Loss %": item.attempt2.loss_percent if item.attempt2 else "",
                "Final Result": item.final_result,
                "Failure Reason": item.reason,
                "Run Folder": str(run_dir),
            })
        return rows

    def save_current_report(self):
        if not any(result.final_result not in ("WAIT", "TESTING") for result in self.results.values()):
            messagebox.showwarning("LAN Port Check", "目前沒有可儲存的測試結果")
            return
        run_dir = self.owner.base / "lan_port_check" / "manual_exports" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        run_dir.mkdir(parents=True, exist_ok=True)
        save_json(
            run_dir / "lan_port_result.json",
            {
                "device_id": self.owner.device_id,
                "router_ip": self.owner.vars["ip"].get(),
                "overall": self._overall(),
                "ports": {port: result.to_dict() for port, result in self.results.items()},
            },
        )
        report = append_lan_report(self.owner.base, self._report_rows(run_dir))
        auto_notice(self.parent.winfo_toplevel(), "LAN Port Check", f"已儲存：\n{report}")

    def _refresh_tree(self):
        existing = self.tree.get_children()
        if existing:
            self.tree.delete(*existing)
        for port in PORTS:
            item = self.results[port]
            ping1 = self._ping_text(item.attempt1)
            ping2 = self._ping_text(item.attempt2)
            state = item.final_result
            self.tree.insert(
                "",
                END,
                values=(
                    port,
                    f"{item.expected_speed}Mb / FULL",
                    item.link,
                    f"{item.actual_speed}Mb" if item.actual_speed else "",
                    item.duplex,
                    ping1,
                    ping2,
                    state,
                    item.reason,
                ),
                tags=(state,),
            )

    @staticmethod
    def _ping_text(result: PingResult | None) -> str:
        if result is None:
            return ""
        if not result.parsed:
            return "PARSE ERROR"
        return f"{result.received}/{result.sent}, Lost={result.lost}"

    def _set_status(self, text: str, style: str):
        self.vars["status"].set(text)
        self.status_label.configure(bootstyle=style)
