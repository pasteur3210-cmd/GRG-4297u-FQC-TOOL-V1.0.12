from __future__ import annotations

from dataclasses import dataclass, asdict, field
from datetime import datetime
from pathlib import Path
import copy
import json
import logging
import uuid


STEP_ORDER = [
    "A01_PON_TO_BRIDGE","A02_WLAN_CH36","A03_LAN_PORT","A04_PON_STATUS","A05_PON_THROUGHPUT",
    "B01_WPS_BUTTON","B02_WLAN_PING","B03_FXS","B04_USB",
    "C01_RESTORE_DEFAULT","C02_RJ45_LAN1","C03_ROUTER_READY","C04_LABEL_CHECK","C05_WAN_DEFAULT",
]
STEP_LABELS = {
    "A01_PON_TO_BRIDGE":"PON → Bridge","A02_WLAN_CH36":"WLAN 5G Channel → 36","A03_LAN_PORT":"LAN Port Test",
    "A04_PON_STATUS":"PON Status / OMCI","A05_PON_THROUGHPUT":"PON Throughput > 1.5Gbps",
    "B01_WPS_BUTTON":"WLAN WPS & Button","B02_WLAN_PING":"WLAN Ping","B03_FXS":"FXS Check","B04_USB":"USB Check",
    "C01_RESTORE_DEFAULT":"Restore Default","C02_RJ45_LAN1":"RJ-45 → LAN1","C03_ROUTER_READY":"Router Ready",
    "C04_LABEL_CHECK":"Label Check","C05_WAN_DEFAULT":"WAN Default Check",
}
STEP_CODE_MAP = {step[:3]: step for step in STEP_ORDER}
TERMINAL_COMPLETED = {"PASS","FAIL","REVIEW","SKIPPED","RETEST_PASS"}
INCOMPLETE_STATES = {"WAIT","READY","TESTING","ACTION_REQUIRED","ERROR"}

@dataclass
class StepResult:
    step_id: str
    label: str
    status: str = "WAIT"
    completed: bool = False
    start_time: str = ""
    end_time: str = ""
    reason: str = ""
    actual: str = ""
    evidence: str = ""
    attempts: list[dict] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


class FQCSession:
    def __init__(self, base: Path, device_id: str, model: str = ""):
        stamp=datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_sn="".join(c for c in device_id if c.isalnum() or c in "-_") or "UNKNOWN"
        self.session_id=f"{stamp}_{safe_sn}_{uuid.uuid4().hex[:6]}"
        self.device_id=device_id
        self.model=model
        self.start_time=datetime.now()
        self.end_time=None
        self.base=base
        self.run_dir=base/"FQC_Runs"/self.session_id
        self.run_dir.mkdir(parents=True,exist_ok=True)
        for phase in ("phase_a","phase_b","phase_c"):
            (self.run_dir/phase).mkdir(exist_ok=True)
        self.steps={step:StepResult(step,STEP_LABELS[step]) for step in STEP_ORDER}
        self.current_index=0
        self.connection_state="ROUTER_ONLINE"
        self.session_status="IN_PROGRESS"
        self.report_saved=False
        self.report_path=""
        self.retest_step_id=None
        self._retest_snapshot=None
        self.phase_ab_checkpoint=False
        self.phase_c_started=False
        self.retest_environment_recovered=False
        self.last_update_time=""
        self.identity_guard={
            "enabled":False,
            "profile":{},
            "sn_value":device_id,
            "sn_range":"SKIP",
            "sn_reason":"",
            "mac_value":"",
            "mac_range":"SKIP",
            "mac_step":"SKIP",
            "mac_reason":"",
            "sn_duplicate_count":0,
            "mac_duplicate_count":0,
            "blocking_result":"SKIP",
        }
        self.verification_run_dir=""
        self.execution=self._logger("execution",logging.INFO)
        self.test=self._logger("test",logging.INFO)
        self.debug=self._logger("debug",logging.DEBUG)
        self.execution.info("FQC_SESSION_START session_id=%s device_id=%s model=%s",self.session_id,device_id,model)
        self.save()

    def _logger(self,name,level):
        logger=logging.getLogger(f"fqc_{name}_{self.session_id}")
        logger.setLevel(level); logger.handlers.clear()
        handler=logging.FileHandler(self.run_dir/f"{name}.log",encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
        logger.addHandler(handler)
        return logger

    @property
    def current_step_id(self):
        return None if self.current_index>=len(STEP_ORDER) else STEP_ORDER[self.current_index]

    def _append_attempt(self, step_id, status, reason, actual, evidence, now):
        step=self.steps[step_id]
        attempt_no=len(step.attempts)+1
        kind="RETEST" if self.retest_step_id==step_id else "NORMAL"
        step.attempts.append({
            "attempt":attempt_no,"kind":kind,"result":status,"time":now,
            "actual":actual,"reason":reason,"evidence":evidence,
        })
        self.test.info("STEP_ATTEMPT step=%s attempt=%s kind=%s result=%s actual=%s reason=%s",
                       step_id,attempt_no,kind,status,actual,reason)

    def set_step(self,step_id,status,reason="",actual="",evidence=""):
        step=self.steps[step_id]
        now=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if status in {"TESTING","ACTION_REQUIRED"} and not step.start_time:
            step.start_time=now
        if status in TERMINAL_COMPLETED or status=="ERROR":
            if not step.start_time: step.start_time=now
            step.end_time=now
        if status in TERMINAL_COMPLETED:
            # First normal result or every explicit retest result gets immutable attempt history.
            if self.retest_step_id==step_id or not step.attempts:
                self._append_attempt(step_id,status,reason,actual,evidence,now)
        step.status=status
        step.completed=status in TERMINAL_COMPLETED
        step.reason=reason; step.actual=actual; step.evidence=evidence
        self.last_update_time=now
        self.test.info("STEP=%s LABEL=%s STATUS=%s COMPLETED=%s ACTUAL=%s REASON=%s EVIDENCE=%s",
                       step_id,step.label,status,step.completed,actual,reason,evidence)
        self.save()

    def advance(self):
        if self.current_index<len(STEP_ORDER): self.current_index+=1
        self.save()

    def begin_retest(self,step_id,allow_incomplete=False):
        if self.session_status=="ABORTED":
            raise ValueError("ABORTED Session 不允許 Retest")
        if step_id not in self.steps:
            raise ValueError(f"未知 Step: {step_id}")
        if self.final_gate_issues() and not allow_incomplete:
            raise ValueError("單項重測需 A01~C05 全部完成，或由 A/B Retest Checkpoint 明確允許")
        if self.retest_step_id:
            raise ValueError(f"已有 Retest 執行中: {self.retest_step_id[:3]}")
        self.retest_step_id=step_id
        self._retest_snapshot=copy.deepcopy(self.steps[step_id])
        self.execution.info(
            "STEP_RETEST_START step=%s previous_result=%s previous_attempts=%s phase_ab_checkpoint=%s phase_c_started=%s",
            step_id,self._retest_snapshot.status,len(self._retest_snapshot.attempts),
            self.phase_ab_checkpoint,self.phase_c_started
        )
        self.session_status="RETESTING"
        self.save()

    def cancel_retest(self,reason="Operator cancelled retest"):
        if not self.retest_step_id: return
        step_id=self.retest_step_id
        if self._retest_snapshot is not None:
            self.steps[step_id]=self._retest_snapshot
        self.execution.info("STEP_RETEST_CANCEL step=%s reason=%s",step_id,reason)
        self.retest_step_id=None; self._retest_snapshot=None
        self.recalculate_completed_status()
        self.save()

    def finish_retest(self):
        if not self.retest_step_id: return
        step_id=self.retest_step_id
        current=self.steps[step_id]
        previous=self._retest_snapshot.status if self._retest_snapshot else ""
        self.execution.info("STEP_RETEST_FINISH step=%s previous=%s current=%s attempts=%s",
                            step_id,previous,current.status,len(current.attempts))
        self.retest_step_id=None; self._retest_snapshot=None
        self.recalculate_completed_status()
        self.save()

    def recalculate_completed_status(self):
        if self.session_status=="ABORTED":
            return
        if self.final_gate_issues():
            self.session_status="IN_PROGRESS"
            return
        overall=self.overall()
        if overall=="FAIL":
            self.session_status="COMPLETED_FAIL"
        elif overall=="REVIEW":
            self.session_status="COMPLETED_REVIEW"
        elif overall=="PASS":
            self.session_status="COMPLETED_PASS"
        elif overall=="ERROR":
            self.session_status="INCOMPLETE"
        else:
            self.session_status="INCOMPLETE"
        self.end_time=datetime.now()

    def overall(self):
        if self.session_status == "ABORTED":
            return "ABORTED"

        statuses=[x.status for x in self.steps.values()]
        guard=self.identity_guard or {}
        identity_enabled=bool(guard.get("enabled",False))
        identity_result=guard.get("blocking_result","SKIP")

        if any(x=="ERROR" for x in statuses):
            return "ERROR"
        if any(x=="FAIL" for x in statuses) or (identity_enabled and identity_result=="FAIL"):
            return "FAIL"
        if any(x=="REVIEW" for x in statuses):
            return "REVIEW"
        if identity_enabled and identity_result=="PENDING":
            return "TESTING"
        if all(x in {"PASS","SKIPPED","RETEST_PASS"} for x in statuses):
            return "PASS"
        return "TESTING"

    def final_gate_issues(self):
        issues=[
            {"step_id":sid,"label":self.steps[sid].label,"status":self.steps[sid].status,"reason":self.steps[sid].reason}
            for sid in STEP_ORDER if not self.steps[sid].completed
        ]
        guard=self.identity_guard or {}
        if guard.get("enabled",False):
            for key,label in (
                ("sn_range","Identity S/N Range"),
                ("mac_range","Identity MAC Range"),
                ("mac_step","Identity MAC Step"),
            ):
                status=guard.get(key,"PENDING")
                if status not in {"PASS","FAIL"}:
                    issues.append({
                        "step_id":"IDENTITY",
                        "label":label,
                        "status":status,
                        "reason":"Identity Guard 尚未取得正式結果",
                    })
        return issues

    def can_finalize(self): return not self.final_gate_issues()

    def finish(self):
        issues=self.final_gate_issues()
        if issues: raise ValueError(f"FINAL_GATE_BLOCKED: {issues}")
        self.end_time=datetime.now()
        self.recalculate_completed_status()
        self.execution.info("FQC_SESSION_COMPLETE session_status=%s overall=%s",self.session_status,self.overall())
        self.save()

    def abort(self,reason="Operator aborted FQC"):
        self.end_time=datetime.now(); self.session_status="ABORTED"
        current=self.retest_step_id or self.current_step_id or "FINAL"
        self.execution.warning("FQC_SESSION_ABORTED reason=%s current_step=%s",reason,current)
        payload={"session_id":self.session_id,"device_id":self.device_id,"abort_time":self.end_time.isoformat(),
                 "abort_at_step":current,"reason":reason,"steps":{k:v.to_dict() for k,v in self.steps.items()}}
        (self.run_dir/"abort_record.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
        self.test.info("SESSION_FINAL_STATUS=ABORTED current_step=%s",current)
        self.save()


    def set_identity_guard(self, **updates):
        self.identity_guard.update(updates)
        enabled=bool(self.identity_guard.get("enabled",False))
        if not enabled:
            blocking="SKIP"
        elif any(self.identity_guard.get(k)=="FAIL" for k in ("sn_range","mac_range","mac_step")):
            blocking="FAIL"
        elif all(self.identity_guard.get(k)=="PASS" for k in ("sn_range","mac_range","mac_step")):
            blocking="PASS"
        else:
            blocking="PENDING"
        self.identity_guard["blocking_result"]=blocking
        self.execution.info(
            "IDENTITY_GUARD_UPDATE enabled=%s sn=%s sn_range=%s mac=%s mac_range=%s mac_step=%s sn_dup=%s mac_dup=%s blocking=%s",
            enabled,
            self.identity_guard.get("sn_value",""),
            self.identity_guard.get("sn_range",""),
            self.identity_guard.get("mac_value",""),
            self.identity_guard.get("mac_range",""),
            self.identity_guard.get("mac_step",""),
            self.identity_guard.get("sn_duplicate_count",0),
            self.identity_guard.get("mac_duplicate_count",0),
            blocking,
        )
        self.test.info(
            "IDENTITY_GUARD result=%s sn_range=%s mac_range=%s mac_step=%s duplicate_info=SN:%s/MAC:%s",
            blocking,
            self.identity_guard.get("sn_range",""),
            self.identity_guard.get("mac_range",""),
            self.identity_guard.get("mac_step",""),
            self.identity_guard.get("sn_duplicate_count",0),
            self.identity_guard.get("mac_duplicate_count",0),
        )
        self.save()
        return blocking

    def mark_report_saved(self,path:Path):
        self.report_saved=True; self.report_path=str(path)
        self.execution.info("FINAL_REPORT_SAVED path=%s",path)
        self.save()

    def save(self):
        payload={"session_id":self.session_id,"device_id":self.device_id,"model":self.model,
                 "start_time":self.start_time.isoformat(),"end_time":self.end_time.isoformat() if self.end_time else "",
                 "current_index":self.current_index,"current_step_id":self.current_step_id,
                 "connection_state":self.connection_state,"session_status":self.session_status,
                 "report_saved":self.report_saved,"report_path":self.report_path,"overall":self.overall(),
                 "retest_step_id":self.retest_step_id,
                 "phase_ab_checkpoint":self.phase_ab_checkpoint,
                 "phase_c_started":self.phase_c_started,
                 "retest_environment_recovered":self.retest_environment_recovered,
                 "last_update_time":self.last_update_time,
                 "identity_guard":self.identity_guard,
                 "verification_run_dir":self.verification_run_dir,
                 "final_gate_issues":self.final_gate_issues(),"steps":{k:v.to_dict() for k,v in self.steps.items()}}
        (self.run_dir/"session.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
        return payload
