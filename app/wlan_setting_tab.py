from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading
import time
import traceback

import ttkbootstrap as tb
from ttkbootstrap.constants import *
from tkinter import messagebox
from .notifications import auto_notice

from .logging_manager import RunLogger
from .wlan_setting_reporting import append_wlan_report, save_json
from router_oqc.wlan_mlo_config import compare_side_effects, build_channel36_payload
from router_oqc.client import RouterError


class WlanSettingTab:
    TARGET_CHANNEL = 36

    def __init__(self, parent, owner):
        self.parent = parent
        self.owner = owner
        self.before = None
        self.after = None
        self.last_run_dir = None
        self.last_apply_response = ""
        self.last_side_effects = {}

        self.vars = {
            "status": tb.StringVar(value="等待讀取 WLAN 設定"),
            "ssid": tb.StringVar(value=""),
            "before_channel": tb.StringVar(value=""),
            "target_channel": tb.StringVar(value="36"),
            "after_channel": tb.StringVar(value=""),
            "band_5g": tb.StringVar(value=""),
            "width_5g": tb.StringVar(value=""),
            "power_5g": tb.StringVar(value=""),
            "channel_2g": tb.StringVar(value=""),
            "side_effect": tb.StringVar(value="尚未檢查"),
            "result": tb.StringVar(value="Result：WAIT"),
        }
        self._build()

    def _build(self):
        controls = tb.Labelframe(
            self.parent,
            text="WLAN 5G Channel Setting",
            padding=10,
        )
        controls.pack(fill=X, padx=8, pady=8)

        tb.Button(
            controls,
            text="1. 讀取目前 WLAN 設定",
            command=self.read_current,
            bootstyle=PRIMARY,
        ).pack(side=LEFT, padx=4)
        tb.Button(
            controls,
            text="2. 預覽修改",
            command=self.preview,
            bootstyle=INFO,
        ).pack(side=LEFT, padx=4)
        self.apply_btn = tb.Button(
            controls,
            text="3. 套用 Channel 36",
            command=self.apply_channel36,
            bootstyle=DANGER,
        )
        self.apply_btn.pack(side=LEFT, padx=4)
        tb.Button(
            controls,
            text="4. 儲存 WLAN 報告與證據",
            command=self.save_current_report,
            bootstyle=SUCCESS,
        ).pack(side=LEFT, padx=4)

        tb.Label(
            self.parent,
            textvariable=self.vars["status"],
            font=("Microsoft JhengHei", 11, "bold"),
        ).pack(anchor=W, padx=16, pady=(0, 8))

        body = tb.Frame(self.parent, padding=8)
        body.pack(fill=BOTH, expand=True)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)

        current = tb.Labelframe(
            body,
            text="目前 / 回讀 WLAN 設定",
            padding=12,
        )
        current.grid(row=0, column=0, sticky=NSEW, padx=(0, 6))

        target = tb.Labelframe(
            body,
            text="目標設定 / 驗證結果",
            padding=12,
        )
        target.grid(row=0, column=1, sticky=NSEW, padx=(6, 0))

        current_fields = [
            ("SSID", "ssid"),
            ("Before Channel 5G", "before_channel"),
            ("Band 5G", "band_5g"),
            ("Channel Width 5G", "width_5g"),
            ("Radio Power 5G", "power_5g"),
            ("Channel 2G", "channel_2g"),
        ]
        for row, (label, key) in enumerate(current_fields):
            tb.Label(current, text=label, width=22).grid(
                row=row, column=0, sticky=W, pady=7
            )
            tb.Entry(
                current,
                textvariable=self.vars[key],
                state="readonly",
                width=36,
            ).grid(row=row, column=1, sticky=EW, pady=7)
        current.columnconfigure(1, weight=1)

        target_fields = [
            ("Target Channel 5G", "target_channel"),
            ("After Channel 5G", "after_channel"),
            ("Side Effect Check", "side_effect"),
        ]
        for row, (label, key) in enumerate(target_fields):
            tb.Label(target, text=label, width=22).grid(
                row=row, column=0, sticky=W, pady=10
            )
            tb.Entry(
                target,
                textvariable=self.vars[key],
                state="readonly",
                width=42,
            ).grid(row=row, column=1, sticky=EW, pady=10)
        target.columnconfigure(1, weight=1)

        self.result_label = tb.Label(
            target,
            textvariable=self.vars["result"],
            font=("Microsoft JhengHei", 18, "bold"),
            bootstyle=SECONDARY,
        )
        self.result_label.grid(
            row=4,
            column=0,
            columnspan=2,
            sticky=W,
            pady=(18, 4),
        )

        tb.Label(
            target,
            text=(
                "保護規則：只允許 5G Channel 改成 36；SSID、Band、"
                "Bandwidth、Power、2.4G 設定不得改變。"
            ),
            wraplength=560,
        ).grid(row=5, column=0, columnspan=2, sticky=W, pady=8)

    @staticmethod
    def _channel_text(value: int) -> str:
        return "Auto(DFS)" if value == 0 else str(value)

    @staticmethod
    def _width_text(value: int) -> str:
        mapping = {0: "20MHz", 1: "40MHz", 2: "80MHz", 3: "160MHz"}
        return mapping.get(value, str(value))

    @staticmethod
    def _power_text(value: int) -> str:
        mapping = {0: "100%", 1: "70%", 2: "50%", 3: "35%", 4: "15%"}
        return mapping.get(value, str(value))

    def _update_snapshot(self, snapshot, after=False):
        if not after:
            self.vars["ssid"].set(snapshot.ssid)
            self.vars["before_channel"].set(
                self._channel_text(snapshot.channel_5g)
            )
            self.vars["band_5g"].set(str(snapshot.band_5g))
            self.vars["width_5g"].set(
                self._width_text(snapshot.channel_width_5g)
            )
            self.vars["power_5g"].set(
                self._power_text(snapshot.txpower_5g)
            )
            self.vars["channel_2g"].set(
                "Auto" if snapshot.channel_2g == 0 else str(snapshot.channel_2g)
            )
        else:
            self.vars["after_channel"].set(
                self._channel_text(snapshot.channel_5g)
            )

    def read_current(self):
        if self.owner.busy:
            return
        try:
            self.owner._credentials()
        except Exception as exc:
            messagebox.showerror("WLAN Setting", str(exc))
            return

        self.owner.busy = True
        self.vars["status"].set("正在讀取 WLAN Basic Settings...")
        threading.Thread(target=self._read_worker, daemon=True).start()

    def _read_worker(self):
        logger = RunLogger(self.owner.base / "wlan_setting")
        client = None
        try:
            logger.execution.info("WLAN_READ_START")
            client = self.owner._new_client(logger.debug.debug)
            client.login(
                self.owner.vars["user"].get(),
                self.owner.password,
            )
            logger.execution.info("ROUTER_LOGIN_SUCCESS")

            web_status, _ = client.fetch_status()
            web_serial = (
                web_status.system.get("Serial Number", "") or ""
            ).strip().upper()
            if web_serial != self.owner.device_id:
                raise ValueError(f"Web S/N 不一致：{web_serial}")
            logger.test.info(
                "T1001 WEB_SN_MATCH PASS value=%s",
                web_serial,
            )

            snapshot, html = client.fetch_wlan_mlo_snapshot()
            self.before = snapshot
            self.last_run_dir = logger.run_dir
            (logger.run_dir / "wlmlobasic_before.html").write_text(
                html,
                encoding="utf-8",
            )
            save_json(
                logger.run_dir / "wlan_before.json",
                snapshot.to_dict(),
            )
            logger.test.info(
                "T1002 WLAN_PAGE_READ PASS channel=%s",
                snapshot.channel_5g,
            )
            self.parent.after(
                0,
                lambda s=snapshot: self._read_finish(s, logger.run_dir),
            )
        except Exception as exc:
            logger.debug.error("%s\n%s", exc, traceback.format_exc())
            self.parent.after(
                0,
                lambda message=str(exc): self._error_finish(message),
            )
        finally:
            if client:
                client.close()
            self.owner.busy = False

    def _read_finish(self, snapshot, run_dir):
        self._update_snapshot(snapshot)
        self.vars["after_channel"].set("")
        self.vars["side_effect"].set("尚未檢查")
        self.vars["result"].set("Result：READ COMPLETE")
        self.result_label.configure(bootstyle=INFO)
        self.vars["status"].set(
            f"WLAN 讀取完成；證據資料夾：{run_dir}"
        )

    def preview(self):
        if self.before is None:
            messagebox.showwarning(
                "WLAN Setting",
                "請先執行「讀取目前 WLAN 設定」。",
            )
            return

        current = self.before.channel_5g
        if current == self.TARGET_CHANNEL:
            self.vars["status"].set(
                "目前已是 Channel 36；套用時會跳過 POST，只進行回讀驗證。"
            )
            self.vars["result"].set("Result：ALREADY CONFIGURED")
            self.result_label.configure(bootstyle=SUCCESS)
        elif current == 0:
            self.vars["status"].set(
                "預覽：Auto(DFS) → Channel 36；其他 WLAN 設定保持不變。"
            )
            self.vars["result"].set("Result：READY")
            self.result_label.configure(bootstyle=INFO)
        else:
            self.vars["status"].set(
                f"目前 Channel={current}，不是預期 Auto(DFS)；"
                "仍可按「套用 Channel 36」，但會記錄為非預期初始狀態。"
            )
            self.vars["result"].set("Result：REVIEW")
            self.result_label.configure(bootstyle=WARNING)

    def apply_channel36(self):
        if self.owner.busy:
            return
        if self.before is None:
            messagebox.showwarning(
                "WLAN Setting",
                "請先讀取目前 WLAN 設定。",
            )
            return
        if self.before.channel_5g not in {0, self.TARGET_CHANNEL}:
            if not messagebox.askyesno(
                "WLAN Setting",
                f"目前 5G Channel 為 {self.before.channel_5g}，"
                "不是 Auto(DFS)。仍要改成 Channel 36 嗎？",
            ):
                return
        if self.before.channel_5g != self.TARGET_CHANNEL:
            if not messagebox.askyesno(
                "WLAN Setting",
                "確定將 5G Channel 修改成 36？\n"
                "程式會在修改後重新讀取並檢查其他 WLAN 設定是否被改變。",
            ):
                return

        self.owner.busy = True
        self.apply_btn.configure(state=DISABLED)
        self.vars["status"].set("正在套用 Channel 36...")
        self.vars["result"].set("Result：APPLYING")
        self.result_label.configure(bootstyle=INFO)
        threading.Thread(target=self._apply_worker, daemon=True).start()


    def _set_recovery_status(self, text: str, result_text: str = "WAITING"):
        self.vars["status"].set(text)
        self.vars["result"].set(f"Result：{result_text}")
        self.result_label.configure(bootstyle=WARNING)

    def _initial_recovery_wait(self, logger, seconds: int = 10):
        logger.execution.info(
            "WLAN_INITIAL_RECOVERY_WAIT_START seconds=%s",
            seconds,
        )
        for remaining in range(seconds, 0, -1):
            self.parent.after(
                0,
                lambda r=remaining: self._set_recovery_status(
                    f"Router 正在重新啟動 WLAN；首次回讀將於 {r} 秒後進行...",
                    "WAITING",
                ),
            )
            time.sleep(1)
        logger.execution.info("WLAN_INITIAL_RECOVERY_WAIT_COMPLETE")

    def _new_recovery_client(self, logger):
        recovery_client = self.owner._new_client(logger.debug.debug)
        recovery_client.login(
            self.owner.vars["user"].get(),
            self.owner.password,
        )
        return recovery_client

    def _recover_readback(
        self,
        logger,
        total_window: float = 60.0,
    ):
        delays = [0.0, 2.0, 3.0]
        attempt = 0
        started = time.monotonic()
        last_error = None

        while (time.monotonic() - started) <= total_window:
            attempt += 1
            if attempt <= len(delays):
                delay = delays[attempt - 1]
            else:
                delay = 5.0

            if delay > 0:
                self.parent.after(
                    0,
                    lambda a=attempt, d=delay: self._set_recovery_status(
                        f"Router 尚未恢復；{d:.0f} 秒後進行 Recovery #{a}...",
                        "RECOVERING",
                    ),
                )
                time.sleep(delay)

            elapsed = time.monotonic() - started
            if elapsed > total_window:
                break

            logger.execution.info(
                "WLAN_RECOVERY_START attempt=%s elapsed=%.1f",
                attempt,
                elapsed,
            )
            self.parent.after(
                0,
                lambda a=attempt: self._set_recovery_status(
                    f"Recovery #{a}：重新連線 / 登入 Router...",
                    "RECOVERING",
                ),
            )

            client = None
            try:
                client = self._new_recovery_client(logger)
                logger.execution.info(
                    "WLAN_RECOVERY_LOGIN_SUCCESS attempt=%s",
                    attempt,
                )
                self.parent.after(
                    0,
                    lambda a=attempt: self._set_recovery_status(
                        f"Recovery #{a}：Router 已恢復，正在回讀 WLAN 設定...",
                        "VERIFYING",
                    ),
                )
                snapshot, html = client.fetch_wlan_mlo_snapshot()
                logger.execution.info(
                    "WLAN_RECOVERY_READBACK_SUCCESS attempt=%s channel=%s",
                    attempt,
                    snapshot.channel_5g,
                )
                logger.test.info(
                    "T1006 WLAN_RECOVERY attempt=%s PASS",
                    attempt,
                )
                return snapshot, html, attempt
            except Exception as exc:
                last_error = exc
                logger.execution.warning(
                    "WLAN_RECOVERY_FAILED attempt=%s type=%s error=%s",
                    attempt,
                    type(exc).__name__,
                    exc,
                )
                logger.debug.error(
                    "WLAN_RECOVERY_EXCEPTION attempt=%s type=%s error=%s\n%s",
                    attempt,
                    type(exc).__name__,
                    exc,
                    traceback.format_exc(),
                )
            finally:
                if client:
                    client.close()

        logger.test.info(
            "T1006 WLAN_RECOVERY FAIL attempts=%s error=%s",
            attempt,
            last_error,
        )
        raise TimeoutError(
            f"Router 在 WLAN Apply 後 {int(total_window)} 秒內未恢復；"
            f"最後錯誤：{last_error}"
        )

    def _apply_worker(self):
        logger = RunLogger(self.owner.base / "wlan_setting")
        client = None
        before = None
        payload = {}
        apply_response = "NOT_SENT"
        apply_ack_state = "NOT_SENT"
        apply_exception = ""

        try:
            logger.execution.info("WLAN_SETTING_START target_channel=36")
            client = self.owner._new_client(logger.debug.debug)
            client.login(
                self.owner.vars["user"].get(),
                self.owner.password,
            )
            logger.execution.info("ROUTER_LOGIN_SUCCESS")

            web_status, _ = client.fetch_status()
            web_serial = (
                web_status.system.get("Serial Number", "") or ""
            ).strip().upper()
            if web_serial != self.owner.device_id:
                raise ValueError(f"Web S/N 不一致：{web_serial}")
            logger.test.info("T1001 WEB_SN_MATCH PASS value=%s", web_serial)

            before, before_html = client.fetch_wlan_mlo_snapshot()
            self.before = before
            logger.execution.info(
                "WLAN_BEFORE_FETCH_SUCCESS channel=%s",
                before.channel_5g,
            )
            logger.test.info(
                "T1002 WLAN_BEFORE channel=%s PASS",
                before.channel_5g,
            )
            (logger.run_dir / "wlmlobasic_before.html").write_text(
                before_html,
                encoding="utf-8",
            )
            save_json(
                logger.run_dir / "wlan_before.json",
                before.to_dict(),
            )

            if before.channel_5g == self.TARGET_CHANNEL:
                apply_response = "SKIPPED_ALREADY_CHANNEL_36"
                apply_ack_state = "SKIPPED"
                logger.execution.info(
                    "WLAN_CHANNEL_APPLY_SKIPPED reason=already_target"
                )
                logger.test.info(
                    "T1005 WLAN_POST SKIP already=36"
                )
                if client:
                    client.close()
                    client = None

                after, after_html, recovery_attempts = self._recover_readback(
                    logger,
                    total_window=20.0,
                )
            else:
                # Build evidence before the single allowed POST.
                payload = build_channel36_payload(before)
                sanitized = dict(payload)
                if "csrftoken" in sanitized:
                    sanitized["csrftoken"] = "<present>"
                if "postSecurityFlag" in sanitized:
                    sanitized["postSecurityFlag"] = "<present>"
                save_json(
                    logger.run_dir / "formWlanMloSetup_payload_sanitized.json",
                    sanitized,
                )

                logger.execution.info("WLAN_POST_START target=36")
                self.parent.after(
                    0,
                    lambda: self._set_recovery_status(
                        "正在送出 Channel 36 設定...",
                        "APPLYING",
                    ),
                )

                try:
                    apply_response, _ = client.apply_wlan_channel36(before)
                    apply_ack_state = "ACK_SUCCESS"
                    self.last_apply_response = apply_response
                    logger.execution.info("WLAN_POST_ACK_SUCCESS")
                    logger.test.info(
                        "T1005 WLAN_POST ACK_SUCCESS REVIEW"
                    )
                    (logger.run_dir / "formWlanMloSetup_response.html").write_text(
                        apply_response,
                        encoding="utf-8",
                    )
                except RouterError as exc:
                    if exc.code in {
                        "CONNECT_TIMEOUT",
                        "CONNECTION_FAILED",
                        "LEGACY_CONNECTION_FAILED",
                        "EMPTY_RESPONSE",
                        "HTTP_ERROR",
                    }:
                        apply_ack_state = "ACK_UNKNOWN"
                        apply_exception = f"{exc.code}: {exc}"
                        apply_response = f"ACK_UNKNOWN:{exc.code}"
                        self.last_apply_response = apply_response
                        logger.execution.warning(
                            "WLAN_POST_ACK_UNKNOWN code=%s error=%s",
                            exc.code,
                            exc,
                        )
                        logger.test.info(
                            "T1005 WLAN_POST ACK_UNKNOWN code=%s REVIEW",
                            exc.code,
                        )
                        logger.debug.warning(
                            "WLAN_POST_RECOVERABLE_EXCEPTION code=%s error=%s\n%s",
                            exc.code,
                            exc,
                            traceback.format_exc(),
                        )
                    else:
                        raise
                except Exception as exc:
                    # Unknown transport failure after POST is treated as ACK unknown,
                    # never as permission to POST again. Read-back decides the result.
                    apply_ack_state = "ACK_UNKNOWN"
                    apply_exception = f"{type(exc).__name__}: {exc}"
                    apply_response = f"ACK_UNKNOWN:{type(exc).__name__}"
                    self.last_apply_response = apply_response
                    logger.execution.warning(
                        "WLAN_POST_ACK_UNKNOWN type=%s error=%s",
                        type(exc).__name__,
                        exc,
                    )
                    logger.test.info(
                        "T1005 WLAN_POST ACK_UNKNOWN type=%s REVIEW",
                        type(exc).__name__,
                    )
                    logger.debug.warning(
                        "WLAN_POST_UNKNOWN_EXCEPTION type=%s error=%s\n%s",
                        type(exc).__name__,
                        exc,
                        traceback.format_exc(),
                    )

                # POST is allowed exactly once. Close the old session regardless of ACK.
                if client:
                    client.close()
                    client = None

                logger.execution.info(
                    "WLAN_POST_COMPLETE ack_state=%s; POST_WILL_NOT_BE_RETRIED",
                    apply_ack_state,
                )

                # Production observation: Router is typically available after ~10 seconds.
                self._initial_recovery_wait(logger, seconds=10)

                after, after_html, recovery_attempts = self._recover_readback(
                    logger,
                    total_window=60.0,
                )

            self.after = after
            self.last_run_dir = logger.run_dir
            (logger.run_dir / "wlmlobasic_after.html").write_text(
                after_html,
                encoding="utf-8",
            )
            save_json(
                logger.run_dir / "wlan_after.json",
                after.to_dict(),
            )
            save_json(
                logger.run_dir / "recovery_attempts.json",
                {
                    "initial_wait_seconds": 0 if apply_ack_state == "SKIPPED" else 10,
                    "recovery_attempts": recovery_attempts,
                    "apply_ack_state": apply_ack_state,
                    "apply_exception": apply_exception,
                    "post_retried": False,
                },
            )

            side_effects = compare_side_effects(before, after)
            self.last_side_effects = side_effects
            channel_ok = after.channel_5g == self.TARGET_CHANNEL
            side_effect_ok = not side_effects

            logger.execution.info(
                "WLAN_READBACK_COMPLETE expected=36 actual=%s",
                after.channel_5g,
            )
            logger.test.info(
                "T1007 WLAN_READBACK expected=36 actual=%s %s",
                after.channel_5g,
                "PASS" if channel_ok else "FAIL",
            )
            logger.test.info(
                "T1008 WLAN_SIDE_EFFECT_CHECK changes=%s %s",
                side_effects,
                "PASS" if side_effect_ok else "FAIL",
            )

            if channel_ok and side_effect_ok:
                result = "PASS"
                reason = ""
            elif not channel_ok:
                result = "FAIL"
                reason = (
                    f"Read-back 不符：Expected=36 Actual={after.channel_5g}"
                )
            else:
                result = "FAIL"
                reason = f"CONFIGURATION SIDE EFFECT：{side_effects}"

            logger.test.info(
                "T1012 WLAN_FINAL %s reason=%s ack_state=%s",
                result,
                reason,
                apply_ack_state,
            )

            result_payload = {
                "device_id": self.owner.device_id,
                "router_ip": self.owner.vars["ip"].get(),
                "before": before.to_dict(),
                "target_channel": self.TARGET_CHANNEL,
                "after": after.to_dict(),
                "apply_response": apply_response,
                "apply_ack_state": apply_ack_state,
                "apply_exception": apply_exception,
                "recovery_attempts": recovery_attempts,
                "post_retried": False,
                "side_effects": side_effects,
                "final_result": result,
                "failure_reason": reason,
            }
            save_json(
                logger.run_dir / "wlan_setting_result.json",
                result_payload,
            )

            report = append_wlan_report(
                self.owner.base,
                self._report_row(
                    logger.run_dir,
                    before,
                    after,
                    apply_response,
                    side_effects,
                    result,
                    reason,
                ),
            )
            logger.execution.info(
                "WLAN_SETTING_COMPLETE result=%s report=%s ack_state=%s recovery_attempts=%s",
                result,
                report,
                apply_ack_state,
                recovery_attempts,
            )
            self.parent.after(
                0,
                lambda: self._apply_finish(
                    before,
                    after,
                    side_effects,
                    result,
                    reason,
                    report,
                ),
            )

        except Exception as exc:
            logger.debug.error("%s\n%s", exc, traceback.format_exc())
            logger.execution.error(
                "WLAN_SETTING_ERROR type=%s error=%s",
                type(exc).__name__,
                exc,
            )
            logger.test.info(
                "T1012 WLAN_FINAL ERROR type=%s error=%s",
                type(exc).__name__,
                exc,
            )
            self.parent.after(
                0,
                lambda message=str(exc): self._error_finish(message),
            )
        finally:
            if client:
                client.close()
            self.owner.busy = False
            self.parent.after(
                0,
                lambda: self.apply_btn.configure(state=NORMAL),
            )

    def _report_row(
        self,
        run_dir,
        before,
        after,
        apply_response,
        side_effects,
        result,
        reason,
    ):
        return {
            "Test Time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "Device ID": self.owner.device_id,
            "Router IP": self.owner.vars["ip"].get(),
            "SSID": before.ssid,
            "Before Channel": self._channel_text(before.channel_5g),
            "Target Channel": "36",
            "After Channel": self._channel_text(after.channel_5g),
            "Band 5G": before.band_5g,
            "Channel Width 5G": self._width_text(before.channel_width_5g),
            "Radio Power 5G": self._power_text(before.txpower_5g),
            "2G Channel": "Auto" if before.channel_2g == 0 else before.channel_2g,
            "Apply Response": (
                "SKIPPED"
                if apply_response == "SKIPPED_ALREADY_CHANNEL_36"
                else (
                    "ACK UNKNOWN / Read-back used"
                    if str(apply_response).startswith("ACK_UNKNOWN:")
                    else "Change setting successfully!"
                )
            ),
            "Side Effect Check": "PASS" if not side_effects else str(side_effects),
            "Final Result": result,
            "Failure Reason": reason,
            "Run Folder": str(run_dir),
        }

    def _apply_finish(
        self,
        before,
        after,
        side_effects,
        result,
        reason,
        report,
    ):
        self._update_snapshot(before)
        self._update_snapshot(after, after=True)
        self.vars["side_effect"].set(
            "PASS - 未發現其他設定變更"
            if not side_effects
            else f"FAIL - {side_effects}"
        )
        self.vars["result"].set(f"Result：{result}")
        self.result_label.configure(
            bootstyle=SUCCESS if result == "PASS" else DANGER
        )
        if result == "PASS":
            self.vars["status"].set(
                f"WLAN Channel 36 設定與回讀驗證完成；報告：{report}"
            )
            auto_notice(
                self.parent.winfo_toplevel(),
                "WLAN Setting",
                f"設定完成：PASS\n{report}",
            )
        else:
            self.vars["status"].set(
                f"WLAN 設定驗證失敗：{reason}"
            )
            messagebox.showerror(
                "WLAN Setting",
                f"FAIL\n{reason}",
            )

    def save_current_report(self):
        if self.before is None or self.after is None:
            messagebox.showwarning(
                "WLAN Setting",
                "目前沒有完成的 WLAN 設定結果可儲存。",
            )
            return
        run_dir = (
            self.owner.base
            / "wlan_setting"
            / "manual_exports"
            / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        )
        run_dir.mkdir(parents=True, exist_ok=True)
        side_effects = compare_side_effects(self.before, self.after)
        result = (
            "PASS"
            if self.after.channel_5g == 36 and not side_effects
            else "FAIL"
        )
        reason = "" if result == "PASS" else "Manual export validation failed"
        save_json(
            run_dir / "wlan_setting_result.json",
            {
                "before": self.before.to_dict(),
                "after": self.after.to_dict(),
                "side_effects": side_effects,
                "final_result": result,
            },
        )
        report = append_wlan_report(
            self.owner.base,
            self._report_row(
                run_dir,
                self.before,
                self.after,
                self.last_apply_response or "MANUAL",
                side_effects,
                result,
                reason,
            ),
        )
        auto_notice(
            self.parent.winfo_toplevel(),
            "WLAN Setting",
            f"已儲存：\n{report}",
        )

    def _error_finish(self, message: str):
        self.vars["status"].set(f"執行錯誤：{message}")
        self.vars["result"].set("Result：ERROR")
        self.result_label.configure(bootstyle=DANGER)
        messagebox.showerror("WLAN Setting", message)
