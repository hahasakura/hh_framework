#!/usr/bin/env python3
"""D02 检查器：验证兼容补丁只更新锁与生成物，破坏接口候选包在核验阶段阻断。"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "engineering" / "cli" / "upgrade" / "upgrade.py"


def _load():
    spec = importlib.util.spec_from_file_location("d02_upgrade", MODULE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_candidate(root: Path, version: str, signature: str, client_logic: str) -> Path:
    cand = root / "candidate"
    (cand / "generated").mkdir(parents=True, exist_ok=True)
    (cand / "generated" / "client_api.py").write_text(
        f"API_SIGNATURE = {signature!r}\n" + client_logic, encoding="utf-8")
    (cand / "manifest.json").write_text(json.dumps({
        "version": version,
        "api": {"client_api.call": signature},
        "generated": ["client_api.py"],
    }), encoding="utf-8")
    return cand


def _run_client(workspace: Path, name: str) -> int:
    return subprocess.run([sys.executable, str(workspace / name)], cwd=str(workspace),
                          capture_output=True, text=True, timeout=20).returncode


def main():
    groups = {"AC01": {}, "AC02": {}}
    errors = []
    try:
        up = _load()
        with tempfile.TemporaryDirectory(prefix="d02-") as td:
            base = Path(td)
            workspace = base / "workspace"
            (workspace / "generated").mkdir(parents=True)
            (workspace / "generated" / "client_api.py").write_text(
                "API_SIGNATURE = 'v1-compatible'\ndef call(x):\n    return 'old:' + str(x)\n", encoding="utf-8")
            (workspace / "release-lock.json").write_text('{"framework_version":"0.9.0"}\n', encoding="utf-8")
            # 两个接入方手写客户端：升级期间不得被覆盖
            client_a = "from generated.client_api import call\nprint(call('A'))\n"
            client_b = "from generated.client_api import call\nprint(call('B'))\n"
            (workspace / "client_a.py").write_text(client_a, encoding="utf-8")
            (workspace / "client_b.py").write_text(client_b, encoding="utf-8")
            handwritten_before = {p.name: p.read_bytes() for p in workspace.glob("client_*.py")}
            expected_api = {"client_api.call": "v2-compatible"}
            cand = _make_candidate(base, "0.9.1", "v2-compatible",
                                   "def call(x):\n    return 'new:' + str(x)\n")
            changes = up.apply_upgrade(cand, workspace, expected_api)
            lock = json.loads((workspace / "release-lock.json").read_text(encoding="utf-8"))
            handwritten_after = {p.name: p.read_bytes() for p in workspace.glob("client_*.py")}
            generated_text = (workspace / "generated" / "client_api.py").read_text(encoding="utf-8")
            rc_a = _run_client(workspace, "client_a.py")
            rc_b = _run_client(workspace, "client_b.py")
            ok1 = (set(changes) == {"generated/client_api.py", "release-lock.json"}
                   and lock.get("framework_version") == "0.9.1"
                   and "new:" in generated_text and "old:" not in generated_text
                   and handwritten_before == handwritten_after
                   and rc_a == 0 and rc_b == 0)
            groups["AC01"]["TEST-082-AC01 compatible-patch-only-lock-generated-handwritten-preserved"] = {
                "status": "passed" if ok1 else "failed", "detail": f"changes={changes} rc={rc_a}/{rc_b}"}
            # AC02: 破坏接口的候选包必须在核验阶段阻断，工作区摘要前后一致
            workspace2 = base / "workspace2"
            (workspace2 / "generated").mkdir(parents=True)
            (workspace2 / "generated" / "client_api.py").write_text("API_SIGNATURE = 'v1-compatible'\ndef call(x): return x\n", encoding="utf-8")
            (workspace2 / "release-lock.json").write_text('{"framework_version":"0.9.0"}\n', encoding="utf-8")
            (workspace2 / "client_a.py").write_text(client_a, encoding="utf-8")
            before2 = up.tree_digest(workspace2)
            bad_cand = _make_candidate(base / "bad", "0.9.2", "v2-breaking",
                                       "def call(x, extra):\n    return 'broken'\n")
            blocked = None
            try:
                up.apply_upgrade(bad_cand, workspace2, expected_api)
            except up.UpgradeBlocked as exc:
                blocked = exc.reason
            after2 = up.tree_digest(workspace2)
            ok2 = blocked is not None and blocked.startswith("API_BREAK") and before2 == after2 \
                and json.loads((workspace2 / "release-lock.json").read_text(encoding="utf-8")).get("framework_version") == "0.9.0"
            groups["AC02"]["TEST-082-AC02 breaking-candidate-blocked-before-write-digest-unchanged"] = {
                "status": "passed" if ok2 else "failed", "detail": f"blocked={blocked} same={before2 == after2}"}
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        for g in groups.values():
            if not g:
                g["error"] = {"status": "failed", "detail": str(exc)}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = total == 2 and passed == total and not errors
    print(json.dumps({"task": "D02", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"D02 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
