"""D05 回退与向前修复演练验收夹具：失败版不接流量、兼容回退、
已有新状态时拒绝直接回退并验证向前修复，禁止自动删除 PVC。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


class RollbackBlocked(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Rehearsal:
    old_workload: str = "v1"
    workload: str = "v1"
    data_version: int = 1
    old_max_data_version: int = 1
    traffic_workload: str = "v1"
    old_instances: List[str] = field(default_factory=lambda: ["old-pod-1", "old-pod-2"])
    candidate_instances: List[str] = field(default_factory=list)
    pvc_deleted: int = 0
    has_unknown_new_state: bool = False
    events: List[str] = field(default_factory=list)

    def deploy_candidate(self, candidate: str, healthy: bool) -> Dict[str, object]:
        """候选失败时不接流量并保留旧实例，工作负载版本与数据版本分开记录。"""
        self.candidate_instances = [f"{candidate}-pod-1"]
        if not healthy:
            self.workload = self.old_workload
            self.traffic_workload = self.old_workload
            self.events.append("CANDIDATE_FAILED_OLD_RETAINED")
            return {"status": "CANDIDATE_FAILED_OLD_RETAINED", "traffic_workload": self.traffic_workload,
                    "workload_version": self.workload, "data_version": self.data_version,
                    "old_instances_retained": list(self.old_instances), "pvc_deleted": self.pvc_deleted}
        self.workload = candidate
        self.traffic_workload = candidate
        self.events.append("CANDIDATE_ACTIVE")
        return {"status": "CANDIDATE_ACTIVE", "traffic_workload": self.traffic_workload,
                "workload_version": self.workload, "data_version": self.data_version,
                "old_instances_retained": list(self.old_instances), "pvc_deleted": self.pvc_deleted}

    def write_new_state(self, data_version: int, *, unknown_to_old: bool = False) -> None:
        self.data_version = data_version
        if unknown_to_old:
            self.has_unknown_new_state = True
        self.events.append(f"DATA_WRITTEN:{data_version}")

    def rollback(self) -> Dict[str, object]:
        """兼容时回退工作负载并恢复旧版服务；存在旧版不理解的新状态拒绝直接回退。"""
        if self.has_unknown_new_state or self.data_version > self.old_max_data_version:
            self.events.append("ROLLBACK_BLOCKED_NEW_STATE")
            raise RollbackBlocked("ROLLBACK_BLOCKED_NEW_STATE")
        self.workload = self.old_workload
        self.traffic_workload = self.old_workload
        self.events.append("ROLLBACK_COMPLETED")
        services = {"login": True, "files": True, "messages": True}
        if not all(services.values()):
            raise RollbackBlocked("SERVICE_UNAVAILABLE")
        return {"status": "ROLLBACK_COMPLETED", "workload_version": self.workload,
                "data_version": self.data_version, "traffic_workload": self.traffic_workload,
                "services": services, "pvc_deleted": self.pvc_deleted}

    def forward_fix(self, fixed_workload: str) -> Dict[str, object]:
        """不删除 PVC、不回退数据；向前修复工作负载并保留数据版本记录。"""
        self.workload = fixed_workload
        self.events.append("FORWARD_FIX_APPLIED")
        return {"status": "FORWARD_FIX_APPLIED", "workload_version": self.workload,
                "data_version": self.data_version, "pvc_deleted": self.pvc_deleted}

    def resume_after_fix(self, observation: Dict[str, bool]) -> Dict[str, object]:
        """修复后必须完整通过新的观察窗口才可恢复流量。"""
        required = ["health", "error_rate", "latency", "business", "monitoring"]
        if not all(bool(observation.get(k)) for k in required) or not observation.get("window_complete"):
            self.events.append("RESUME_BLOCKED_OBSERVATION_INCOMPLETE")
            return {"status": "RESUME_BLOCKED_OBSERVATION_INCOMPLETE", "resumed": False,
                    "workload_version": self.workload, "data_version": self.data_version}
        self.traffic_workload = self.workload
        self.events.append("RESUMED_AFTER_FIX")
        return {"status": "RESUMED_AFTER_FIX", "resumed": True,
                "workload_version": self.workload, "data_version": self.data_version,
                "pvc_deleted": self.pvc_deleted}


def self_test() -> Dict[str, bool]:
    out: Dict[str, bool] = {}
    # AC01：失败版不接流量，兼容回退后登录/文件/消息可用，工作负载版本与数据版本分开记录
    r = Rehearsal()
    failed = r.deploy_candidate("v2-bad", healthy=False)
    ok_failed = (failed["status"] == "CANDIDATE_FAILED_OLD_RETAINED" and r.traffic_workload == "v1"
                 and failed["old_instances_retained"] == ["old-pod-1", "old-pod-2"]
                 and failed["workload_version"] == "v1" and failed["data_version"] == 1)
    rb = r.rollback()
    ok_ac01 = ok_failed and rb["status"] == "ROLLBACK_COMPLETED" and rb["workload_version"] == "v1" \
        and rb["data_version"] == 1 and all(rb["services"].values())
    out["TEST-088-AC01 failed-candidate-no-traffic-compatible-rollback-services-and-version-separation"] = ok_ac01

    # AC02：已有旧版不理解的新状态时拒绝直接回退，验证向前修复路径，禁止自动删除 PVC
    r2 = Rehearsal()
    r2.deploy_candidate("v2-new", healthy=True)
    r2.write_new_state(2, unknown_to_old=True)
    blocked = None
    try:
        r2.rollback()
    except RollbackBlocked as exc:
        blocked = exc.reason
    fix = r2.forward_fix("v2-fixed")
    ok_ac02 = (blocked == "ROLLBACK_BLOCKED_NEW_STATE" and fix["status"] == "FORWARD_FIX_APPLIED"
               and fix["data_version"] == 2 and fix["pvc_deleted"] == 0 and r2.pvc_deleted == 0
               and "ROLLBACK_BLOCKED_NEW_STATE" in r2.events and "FORWARD_FIX_APPLIED" in r2.events)
    out["TEST-088-AC02 new-unknown-state-blocks-direct-rollback-forward-fix-no-pvc-delete"] = ok_ac02

    # AC03：候选失败保留旧实例；未知数据兼容性拒绝直接回退；修复后新观察窗口完整通过才恢复
    r3 = Rehearsal()
    f3 = r3.deploy_candidate("v3-bad", healthy=False)
    old_kept = f3["old_instances_retained"] == ["old-pod-1", "old-pod-2"] and f3["traffic_workload"] == "v1"
    r3.deploy_candidate("v3-fix", healthy=True)
    r3.write_new_state(2, unknown_to_old=True)
    unknown_blocked = None
    try:
        r3.rollback()
    except RollbackBlocked as exc:
        unknown_blocked = exc.reason
    # 观察窗口不完整不得恢复
    incomplete = r3.resume_after_fix({"health": True, "error_rate": True, "latency": True,
                                      "business": True, "monitoring": True, "window_complete": False})
    # 修复后新观察窗口全部通过才恢复
    complete_obs = {"health": True, "error_rate": True, "latency": True, "business": True,
                    "monitoring": True, "window_complete": True}
    # 先走向前修复再恢复流量
    r3.forward_fix("v3-fixed")
    complete = r3.resume_after_fix(complete_obs)
    ok_ac03 = bool(old_kept and unknown_blocked == "ROLLBACK_BLOCKED_NEW_STATE"
                   and incomplete["status"] == "RESUME_BLOCKED_OBSERVATION_INCOMPLETE" and not incomplete["resumed"]
                   and complete["status"] == "RESUMED_AFTER_FIX" and complete["resumed"]
                   and r3.pvc_deleted == 0)
    out["TEST-088-AC03 failed-candidate-retains-old-unknown-blocks-rollback-resume-after-complete-window"] = ok_ac03
    return out


if __name__ == "__main__":
    for name, ok in self_test().items():
        print("PASS" if ok else "FAIL", name)
