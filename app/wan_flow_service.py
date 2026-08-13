from __future__ import annotations

import json
import traceback
from pathlib import Path

from router_oqc.client import RouterClient
from router_oqc.wan_config_client import read_wan, apply_bridge_vlan160

from .automation_result import AutomationResult
from .configuration_profiles import BRIDGE_VLAN160, FACTORY_PRECHECK, compare_config
from .configuration_reporting import save_json


class WanBridgeFlowService:
    """A01 production service.

    This service deliberately does not operate ConfigurationTab buttons/GUI state.
    It calls the already validated WAN parser/apply functions directly and returns
    one explicit AutomationResult. Final verdict always comes from read-back.
    """

    def __init__(
        self,
        *,
        session,
        router_ip: str,
        protocol: str,
        username: str,
        password: str,
        device_id: str,
        timeout: float = 12.0,
    ):
        self.session = session
        self.router_ip = router_ip
        self.protocol = protocol
        self.username = username
        self.password = password
        self.device_id = device_id
        self.timeout = timeout
        self.result = AutomationResult()
        self.evidence_dir = session.run_dir / "phase_a" / "A01_PON_TO_BRIDGE"
        self.evidence_dir.mkdir(parents=True, exist_ok=True)

    def _client(self):
        return RouterClient(
            self.router_ip,
            protocol=self.protocol,
            timeout=self.timeout,
            verify_tls=False,
            debug=self.session.debug.debug,
        )

    def _verify_sn(self, client):
        status, _ = client.fetch_status()
        web_sn = (status.system.get("Serial Number", "") or "").strip().upper()
        if web_sn != self.device_id:
            raise ValueError(
                f"Web S/N 不一致：Expected={self.device_id} Actual={web_sn}"
            )
        self.session.test.info(
            "A01-T00 WEB_SN expected=%s actual=%s PASS",
            self.device_id, web_sn
        )

    def _log_target_fields(self, actual, prefix: str):
        failed = []
        for field, expected in BRIDGE_VLAN160.items():
            if field in {"profile_name", "index"}:
                continue
            got = getattr(actual, field, None)
            ok = got == expected
            self.session.test.info(
                "A01-%s FIELD=%s expected=%s actual=%s %s",
                prefix, field, expected, got, "PASS" if ok else "FAIL"
            )
            if not ok:
                failed.append({"field": field, "expected": expected, "actual": got})
        return failed

    def _save_wan(self, name: str, config, html: str):
        (self.evidence_dir / f"{name}.html").write_text(html, encoding="utf-8")
        save_json(self.evidence_dir / f"{name}.json", config.to_dict())

    def execute(self) -> AutomationResult:
        client = None
        self.result.start("READING")
        self.session.execution.info("A01_START")
        try:
            client = self._client()
            client.login(self.username, self.password)
            self.session.execution.info("A01_LOGIN_SUCCESS")
            self._verify_sn(client)

            configs, token, before_html = read_wan(client)
            if not configs:
                raise ValueError("WAN 設定頁未解析到任何 Interface")
            before = configs[0]
            self._save_wan("before_wan", before, before_html)
            self.session.execution.info(
                "A01_WAN_READ_COMPLETE interface=%s mode=%s vlan=%s vid=%s",
                before.name, before.channel_mode, before.vlan, before.vid
            )

            target_issues = compare_config(before, BRIDGE_VLAN160)
            factory_issues = compare_config(before, FACTORY_PRECHECK)

            if not target_issues:
                self.result.already_target = True
                self.result.operation_state = "VERIFYING"
                self.session.execution.info("A01_ALREADY_TARGET apply=SKIPPED")
                self.session.test.info("A01-T01 ALREADY_TARGET PASS")
            else:
                if factory_issues:
                    reason = (
                        "CURRENT_WAN_NOT_FACTORY_DEFAULT_AND_NOT_TARGET: "
                        + json.dumps(factory_issues, ensure_ascii=False)
                    )
                    self.session.execution.warning("A01_PRECHECK_FAIL %s", reason)
                    self.result.finish(
                        "FAIL",
                        "FAIL",
                        reason=reason,
                        actual=f"{before.channel_mode} / VLAN {before.vid}",
                        evidence=str(self.evidence_dir),
                    )
                    save_json(self.evidence_dir / "automation_result.json", self.result.to_dict())
                    self.session.test.info("A01-FINAL FAIL reason=%s", reason)
                    return self.result

                self.result.operation_state = "APPLYING"
                self.session.execution.info("A01_APPLY_START target=Bridge_VLAN160")
                apply_result = apply_bridge_vlan160(client, token)
                self.result.applied = True
                (self.evidence_dir / "apply_response.html").write_text(
                    apply_result.response_text, encoding="utf-8"
                )
                masked = [
                    (key, "<present>" if key in {"csrftoken", "postSecurityFlag"} else value)
                    for key, value in apply_result.payload
                ]
                save_json(
                    self.evidence_dir / "apply_payload_sanitized.json",
                    {"fields": masked, "postSecurityFlag_present": True},
                )
                self.session.execution.info("A01_APPLY_COMPLETE ack=SUCCESS")

            # Mandatory authoritative read-back for both APPLY and ALREADY_TARGET paths.
            self.result.operation_state = "VERIFYING"
            self.session.execution.info("A01_READBACK_START")
            configs2, _, after_html = read_wan(client)
            if not configs2:
                raise ValueError("WAN Read-back 未解析到任何 Interface")
            after = configs2[0]
            self._save_wan("after_wan", after, after_html)

            issues = self._log_target_fields(after, "RB")
            if issues:
                reason = "READBACK_MISMATCH: " + json.dumps(issues, ensure_ascii=False)
                self.result.finish(
                    "FAIL",
                    "FAIL",
                    reason=reason,
                    actual=f"{after.channel_mode} / VLAN {after.vid}",
                    evidence=str(self.evidence_dir),
                )
                self.session.execution.info("A01_FINAL FAIL reason=%s", reason)
                self.session.test.info("A01-FINAL FAIL reason=%s", reason)
            else:
                reason = "ALREADY_TARGET_READBACK_VERIFIED" if self.result.already_target else "APPLY_AND_READBACK_VERIFIED"
                self.result.finish(
                    "PASS",
                    "PASS",
                    reason=reason,
                    actual="Bridge VLAN 160",
                    evidence=str(self.evidence_dir),
                )
                self.session.execution.info(
                    "A01_FINAL PASS already_target=%s applied=%s",
                    self.result.already_target, self.result.applied
                )
                self.session.test.info(
                    "A01-FINAL PASS already_target=%s applied=%s",
                    self.result.already_target, self.result.applied
                )

            save_json(self.evidence_dir / "automation_result.json", self.result.to_dict())
            return self.result

        except Exception as exc:
            self.session.debug.error(
                "A01_EXCEPTION type=%s error=%s\n%s",
                type(exc).__name__, exc, traceback.format_exc()
            )
            self.session.execution.error(
                "A01_FINAL ERROR type=%s error=%s",
                type(exc).__name__, exc
            )
            self.session.test.info(
                "A01-FINAL ERROR type=%s error=%s",
                type(exc).__name__, exc
            )
            self.result.finish(
                "ERROR",
                "ERROR",
                reason=f"{type(exc).__name__}: {exc}",
                evidence=str(self.evidence_dir),
            )
            save_json(self.evidence_dir / "automation_result.json", self.result.to_dict())
            return self.result
        finally:
            if client:
                client.close()
