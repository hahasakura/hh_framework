"""D08 单一写入权切换与恢复验收夹具：V3-B03 无新写入直接恢复、
已有新写入时冻结/反向补齐/对账，以及契约不一致与写路径不可对齐时的阻断和降级。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


class CutoverBlocked(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Record:
    version: int
    idempotency_key: str
    message_offset: int
    side_effect: str


@dataclass
class Store:
    records: Dict[str, Record] = field(default_factory=dict)
    side_effects: List[str] = field(default_factory=list)

    def write(self, version: int, key: str, offset: int, effect: str) -> bool:
        """按幂等键写入；重复键不产生重复记录或重复副作用。"""
        if key in self.records:
            return False
        self.records[key] = Record(version, key, offset, effect)
        self.side_effects.append(effect)
        return True


class Cutover:
    def __init__(self) -> None:
        self.source = Store()
        self.target = Store()
        self.state = "SOURCE_ONLY"
        self.write_owner = "source"
        self.read_only_gray = False

    def write_source(self, version: int, key: str, offset: int, effect: str) -> bool:
        if self.write_owner != "source":
            raise CutoverBlocked("NOT_WRITE_OWNER")
        return self.source.write(version, key, offset, effect)

    def write_target(self, version: int, key: str, offset: int, effect: str) -> bool:
        if self.write_owner != "target":
            raise CutoverBlocked("NOT_WRITE_OWNER")
        return self.target.write(version, key, offset, effect)

    def switch_to_target(self, local_contract: str, target_contract: str, *,
                         write_path_aligned: bool = True) -> str:
        """契约不一致禁止切换；写路径无法对齐时仅灰度读，不授予目标写权。"""
        if local_contract != target_contract:
            raise CutoverBlocked("CONTRACT_MISMATCH")
        if not write_path_aligned:
            self.read_only_gray = True
            self.state = "READ_ONLY_GRAY"
            self.write_owner = "none"
            return self.state
        self.read_only_gray = False
        self.state = "TARGET_ONLY"
        self.write_owner = "target"
        return self.state

    def switch_back(self, *, reverse_safe: bool = True) -> str:
        """无新写入直接恢复；已有新写入先冻结、反向补齐并对账；无法安全反向时保持单一写入方。"""
        if self.state == "READ_ONLY_GRAY":
            self.state = "SOURCE_ONLY"
            self.write_owner = "source"
            return self.state
        if self.state != "TARGET_ONLY":
            raise CutoverBlocked("INVALID_STATE")
        new_keys = [k for k in self.target.records if k not in self.source.records]
        if not new_keys:
            # 无新写入：直接恢复，源侧仍为唯一写入方
            self.state = "SOURCE_ONLY"
            self.write_owner = "source"
            return self.state
        if not reverse_safe:
            # 不能安全反向同步：维持唯一写入方并向前修复
            self.state = "FORWARD_FIX_ONLY"
            self.write_owner = "target"
            return self.state
        # 已有新写入：冻结目标写入，按消息位置反向补齐并核对幂等键/版本/副作用
        self.state = "FROZEN"
        self.write_owner = "none"
        ordered = sorted(new_keys, key=lambda k: (self.target.records[k].message_offset, k))
        for key in ordered:
            rec = self.target.records[key]
            self.source.write(rec.version, rec.idempotency_key, rec.message_offset, rec.side_effect)
        if not self.reconcile():
            raise CutoverBlocked("RECONCILE_MISMATCH")
        self.state = "SOURCE_ONLY"
        self.write_owner = "source"
        return self.state

    def reconcile(self) -> bool:
        """核对记录版本、幂等键、消息位置及副作用，要求无重复、无丢失。"""
        for key, rec in self.source.records.items():
            other = self.target.records.get(key)
            if other is not None and (other.version != rec.version or other.message_offset != rec.message_offset):
                return False
        source_keys = set(self.source.records)
        target_keys = set(self.target.records)
        if not target_keys.issubset(source_keys):
            return False
        # 幂等键与消息位置唯一，副作用数量与唯一键一致（无重复业务效果）
        keys = [r.idempotency_key for r in self.source.records.values()]
        offsets = [r.message_offset for r in self.source.records.values()]
        effects = [r.side_effect for r in self.source.records.values()]
        return (len(keys) == len(set(keys)) and len(offsets) == len(set(offsets))
                and len(effects) == len(set(keys)) == len(self.source.side_effects)
                and len(set(self.source.side_effects)) == len(self.source.side_effects))


def self_test() -> Dict[str, bool]:
    out: Dict[str, bool] = {}

    # AC01a：无新写入时直接恢复
    c1 = Cutover()
    c1.write_source(1, "k0", 10, "effect-0")
    c1.switch_to_target("v1", "v1")
    state = c1.switch_back(reverse_safe=True)
    out["TEST-087-AC01 no-new-writes-direct-restore"] = bool(
        state == "SOURCE_ONLY" and c1.write_owner == "source" and c1.reconcile()
        and len(c1.source.side_effects) == 1)

    # AC01b：已有新写入时冻结、反向补齐并对账（版本/幂等键/消息位置/副作用无重复丢失）
    c2 = Cutover()
    c2.write_source(1, "k0", 10, "effect-0")
    c2.switch_to_target("v1", "v1")
    c2.write_target(2, "k1", 20, "effect-1")
    c2.write_target(2, "k2", 30, "effect-2")
    # 重复写入同一幂等键不产生新效果
    dup_blocked = c2.write_target(2, "k2", 30, "effect-2")
    state2 = c2.switch_back(reverse_safe=True)
    source_keys = set(c2.source.records)
    out["TEST-087-AC01 new-writes-freeze-reverse-reconcile"] = bool(
        not dup_blocked and state2 == "SOURCE_ONLY" and c2.reconcile()
        and source_keys == {"k0", "k1", "k2"}
        and len(c2.source.side_effects) == 3
        and [c2.source.records[k].message_offset for k in ("k0", "k1", "k2")] == [10, 20, 30])

    # AC02：本地与远端契约不一致不得切换
    c3 = Cutover()
    c3.write_source(1, "a0", 10, "e0")
    blocked = None
    try:
        c3.switch_to_target("v1", "v2")
    except CutoverBlocked as exc:
        blocked = exc.reason
    out["TEST-087-AC02 contract-mismatch-blocks-switch"] = bool(
        blocked == "CONTRACT_MISMATCH" and c3.state == "SOURCE_ONLY" and c3.write_owner == "source")

    # AC02：写路径无法对齐仅灰度读，不授予目标写权
    gray = Cutover().switch_to_target("v1", "v1", write_path_aligned=False)
    c4 = Cutover()
    s4 = c4.switch_to_target("v1", "v1", write_path_aligned=False)
    target_write_blocked = None
    try:
        c4.write_target(1, "x", 1, "e")
    except CutoverBlocked as exc:
        target_write_blocked = exc.reason
    out["TEST-087-AC02 write-path-misaligned-read-only-gray"] = bool(
        gray == "READ_ONLY_GRAY" and s4 == "READ_ONLY_GRAY" and target_write_blocked == "NOT_WRITE_OWNER")

    # AC02：不能安全反向同步时维持唯一写入方并向前修复
    c5 = Cutover()
    c5.write_source(1, "k0", 10, "e0")
    c5.switch_to_target("v1", "v1")
    c5.write_target(2, "k1", 20, "e1")
    state5 = c5.switch_back(reverse_safe=False)
    forward_ok = c5.write_target(2, "k2", 30, "e2")
    source_write_blocked = None
    try:
        c5.write_source(2, "bad", 40, "bad")
    except CutoverBlocked as exc:
        source_write_blocked = exc.reason
    out["TEST-087-AC02 reverse-unsafe-keep-single-writer-forward-fix"] = bool(
        state5 == "FORWARD_FIX_ONLY" and c5.write_owner == "target" and forward_ok
        and source_write_blocked == "NOT_WRITE_OWNER")
    return out


if __name__ == "__main__":
    for name, ok in self_test().items():
        print("PASS" if ok else "FAIL", name)
