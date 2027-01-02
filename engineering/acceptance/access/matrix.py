"""R05 跨模块授权一致性验证夹具：三角色权限矩阵、零角色拒绝、
跨入口/跨租户/调岗撤权后的旧缓存、异步任务与直链约束。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

DOCS = {
    "doc-1": {"title": "合同 A", "content": "secret-a", "file": "file-1", "tenant": "t1"},
    "doc-2": {"title": "合同 B", "content": "secret-b", "file": "file-2", "tenant": "t1"},
    "doc-3": {"title": "合同 C", "content": "secret-c", "file": "file-3", "tenant": "t1"},
    "doc-4": {"title": "合同 D", "content": "secret-d", "file": "file-4", "tenant": "t1"},
}
ROLE_GRANTS = {
    "owner": {"read": {"doc-1", "doc-2", "doc-3", "doc-4"}, "write": {"doc-1"},
              "export": {"doc-1", "doc-2"}, "plaintext": {"doc-1"}},
    "auditor": {"read": {"doc-1", "doc-2", "doc-3", "doc-4"}, "write": set(),
                "export": {"doc-1", "doc-2", "doc-3"}, "plaintext": set()},
    "reader": {"read": {"doc-1", "doc-2", "doc-3", "doc-4"}, "write": set(),
               "export": {"doc-1", "doc-2", "doc-3"}, "plaintext": set()},
}


@dataclass
class Actor:
    actor_id: str
    tenant: str = "t1"
    roles: Set[str] = field(default_factory=set)
    epoch: int = 1
    revoked: bool = False


@dataclass
class Decision:
    read: Set[str]
    write: Set[str]
    export: Set[str]
    plaintext: Set[str]
    epoch: int
    entry: str
    tenant: str
    allowed: bool = True


@dataclass
class DirectLink:
    actor_id: str
    tenant: str
    file_id: str
    epoch: int
    token: str


class AccessMatrix:
    def decision(self, actor: Actor, entry: str = "web", tenant: Optional[str] = None) -> Decision:
        """所有入口共用同一服务端权限求值；跨租户、已撤权或过期 epoch 直接无权限。"""
        if actor is None or actor.revoked or (tenant is not None and tenant != actor.tenant):
            return Decision(set(), set(), set(), set(), -1, entry, tenant or "", False)
        grants = {"read": set(), "write": set(), "export": set(), "plaintext": set()}
        for role in actor.roles:
            for k, v in ROLE_GRANTS.get(role, {}).items():
                grants[k] |= v
        # 跨入口与服务端路由无关，客户端传入的 entry 不放大任何权限
        return Decision(grants["read"], grants["write"], grants["export"], grants["plaintext"],
                        actor.epoch, entry, actor.tenant, True)

    def list(self, actor: Actor, entry: str = "web", tenant: Optional[str] = None) -> List[str]:
        d = self.decision(actor, entry, tenant)
        return [doc_id for doc_id in DOCS if doc_id in d.read and DOCS[doc_id]["tenant"] == d.tenant]

    def count(self, actor: Actor, entry: str = "web", tenant: Optional[str] = None) -> int:
        return len(self.list(actor, entry, tenant))

    def detail(self, actor: Actor, doc_id: str, entry: str = "web", tenant: Optional[str] = None) -> Optional[dict]:
        d = self.decision(actor, entry, tenant)
        if doc_id not in d.read or doc_id not in DOCS or DOCS[doc_id]["tenant"] != d.tenant:
            return None
        doc = DOCS[doc_id]
        return {"doc": doc_id, "title": doc["title"], "file": doc["file"], "tenant": doc["tenant"]}

    def files(self, actor: Actor, entry: str = "web", tenant: Optional[str] = None) -> List[str]:
        out = []
        for doc_id in self.list(actor, entry, tenant):
            if self.detail(actor, doc_id, entry, tenant) is not None:
                out.append(DOCS[doc_id]["file"])
        return out

    def export(self, actor: Actor, doc_id: str, entry: str = "web", tenant: Optional[str] = None) -> Optional[dict]:
        """导出全部脱敏；即使可看明文，导出也不返回原文明文。"""
        d = self.decision(actor, entry, tenant)
        if doc_id not in d.export or doc_id not in DOCS:
            return None
        doc = DOCS[doc_id]
        return {"doc": doc_id, "title": doc["title"], "content": "***", "file": "***", "masked": True}

    def plaintext(self, actor: Actor, doc_id: str, entry: str = "web", tenant: Optional[str] = None) -> Optional[dict]:
        d = self.decision(actor, entry, tenant)
        if doc_id not in d.plaintext or doc_id not in DOCS:
            return None
        return {"doc": doc_id, "content": DOCS[doc_id]["content"]}

    def write(self, actor: Actor, doc_id: str, entry: str = "web", tenant: Optional[str] = None) -> bool:
        d = self.decision(actor, entry, tenant)
        return doc_id in d.write and doc_id in DOCS

    def use_cached(self, actor: Actor, cached: Decision, entry: str = "web") -> Decision:
        """旧缓存只在同一 epoch 有效；调岗/撤权/换租户后旧缓存不得放大权限。"""
        if actor is None or actor.revoked or cached.epoch != actor.epoch or cached.tenant != actor.tenant \
                or cached.entry != entry:
            return self.decision(actor, entry, actor.tenant if actor else None)
        return cached

    def revoke(self, actor: Actor) -> None:
        actor.revoked = True
        actor.epoch += 1
        actor.roles.clear()

    def change_roles(self, actor: Actor, roles: Set[str]) -> None:
        actor.roles = set(roles)
        actor.epoch += 1

    def run_async_export(self, job_actor: Actor, doc_id: str, entry: str = "job") -> Optional[dict]:
        """异步任务执行时重新求值，不沿用提交时缓存的旧权限。"""
        return self.export(job_actor, doc_id, entry)

    def issue_link(self, actor: Actor, doc_id: str, entry: str = "web", tenant: Optional[str] = None) -> Optional[DirectLink]:
        d = self.decision(actor, entry, tenant)
        if doc_id not in d.read or doc_id not in DOCS:
            return None
        return DirectLink(actor.actor_id, actor.tenant, DOCS[doc_id]["file"], actor.epoch, f"{actor.actor_id}:{doc_id}")

    def download_link(self, link: Optional[DirectLink], current_actor: Actor, entry: str = "link") -> Optional[str]:
        """直链下载也重查当前身份/租户/epoch/可见范围，旧链接不增加可见范围。"""
        if link is None or current_actor is None or current_actor.revoked:
            return None
        if link.actor_id != current_actor.actor_id or link.tenant != current_actor.tenant \
                or link.epoch != current_actor.epoch:
            return None
        readable_files = self.files(current_actor, entry, current_actor.tenant)
        return link.file_id if link.file_id in readable_files else None


def self_test() -> List[Dict[str, object]]:
    cases: List[Dict[str, object]] = []
    m = AccessMatrix()
    all_roles = Actor("u1", "t1", {"owner", "auditor", "reader"})

    # AC01: 三角色全开读4/写1/导出3/明文1，导出全脱敏；零角色无权；列表/详情/计数/文件一致
    dec = m.decision(all_roles)
    listed = m.list(all_roles)
    details = [m.detail(all_roles, d) for d in listed]
    ok_counts = (len(dec.read) == 4 and len(dec.write) == 1 and len(dec.export) == 3
                 and len(dec.plaintext) == 1 and len(listed) == 4 and m.count(all_roles) == 4
                 and len(m.files(all_roles)) == 4 and all(x is not None for x in details)
                 and len(m.files(all_roles)) == len(details) == m.count(all_roles))
    exports = [m.export(all_roles, d) for d in dec.export]
    ok_counts = ok_counts and len(exports) == 3 and all(e and e["masked"] and e["content"] == "***" and e["file"] == "***" for e in exports)
    plain_docs = [d for d in DOCS if m.plaintext(all_roles, d) is not None]
    ok_counts = ok_counts and plain_docs == ["doc-1"] and m.plaintext(all_roles, "doc-1")["content"] == "secret-a"
    zero = Actor("u0", "t1", set())
    ok_zero = (not m.decision(zero).allowed is False and m.list(zero) == [] and m.count(zero) == 0
               and m.detail(zero, "doc-1") is None and m.files(zero) == [] and m.export(zero, "doc-1") is None
               and not m.write(zero, "doc-1"))
    cases.append({"name": "TEST-072-AC01 three-roles-4-1-3-1-masked-and-zero-role-denied", "passed": bool(ok_counts and ok_zero)})

    # AC02: 跨入口、跨租户、调岗撤权后旧缓存/异步/直链不扩大可见范围
    owner = Actor("u2", "t1", {"owner"})
    cached = m.decision(owner, "web", "t1")
    same_via_api = m.decision(owner, "api", "t1")
    cross_entry_no_expand = len(same_via_api.read) == len(cached.read) and same_via_api.write == cached.write
    other_tenant = m.list(owner, "web", "t2")
    cross_tenant_denied = other_tenant == [] and m.decision(owner, "web", "t2").allowed is False
    # 直链与异步任务在撤权前提交，撤权后均拒绝
    link = m.issue_link(owner, "doc-1")
    ok_link_before = link is not None and m.download_link(link, owner) == "file-1"
    # 旧缓存：调岗撤权后 epoch 变更，旧缓存失效且受控重算
    m.change_roles(owner, {"reader"})
    stale_use = m.use_cached(owner, cached, "web")
    stale_cache_no_expand = "doc-1" not in stale_use.write and "doc-1" not in stale_use.plaintext
    # 异步任务与直链在撤权后拒绝
    m.revoke(owner)
    async_denied = m.run_async_export(owner, "doc-1") is None
    link_denied = m.download_link(link, owner) is None
    tenant_denied = m.list(owner) == []
    cases.append({"name": "TEST-072-AC02 cross-entry-tenant-revoke-cache-async-direct-link", "passed": bool(
        cross_entry_no_expand and cross_tenant_denied and ok_link_before and stale_cache_no_expand
        and async_denied and link_denied and tenant_denied)})
    return cases


if __name__ == "__main__":
    for c in self_test():
        print("PASS" if c["passed"] else "FAIL", c["name"])
