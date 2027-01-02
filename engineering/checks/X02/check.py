#!/usr/bin/env python3
"""X02 检查器：离线导入、预检拒绝与断网安装/重装合同验收。"""
import hashlib
import importlib.util
import io
import json
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "engineering" / "acceptance" / "offline" / "offline.py"
MANIFEST = ROOT / "build" / "installer" / "manifest.json"
STATIC = b"<!doctype html><html><body>hh-framework</body></html>"
SERVER_IMAGE = b"HH-SERVER-SYNTHETIC-IMAGE-V1"


def load_module():
    spec = importlib.util.spec_from_file_location("x02_offline", MODULE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def rewrite_tar(src, dst, mutate):
    """读取归档并交给 mutate(name, data) 改写，用于构造拒绝样本。"""
    with tarfile.open(src, "r:gz") as tar:
        items = [(m.name, tar.extractfile(m).read()) for m in tar.getmembers() if m.isfile()]
    out = {}
    additions = []
    for name, data in items:
        result = mutate(name, data)
        if result is None:
            continue
        if isinstance(result, list):
            additions.extend(result)
        else:
            out[name] = result
    for name, data in additions:
        out[name] = data
    with tarfile.open(dst, "w:gz") as tar:
        for name, data in out.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))


def main():
    groups = {"AC01": {}, "AC02": {}, "AC03": {}}
    errors = []
    if not MODULE.is_file() or not MANIFEST.is_file():
        print(json.dumps({"task": "X02", "ok": False, "groups": groups, "total_passed": 0,
                          "total_cases": 0, "errors": ["missing X02 files"], "summary": "X02 0/0"}, ensure_ascii=False))
        return 1
    mod = load_module()
    tmp = Path(tempfile.mkdtemp(prefix="x02-"))
    try:
        # 仓库内离线清单可解析且无凭据字段
        repo_manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        groups["AC01"]["TEST-092-AC01 repo-manifest-format-and-single-server"] = {
            "status": "passed" if (repo_manifest.get("format") == "hh-offline-import/v1"
                                   and repo_manifest.get("singleServer") == "hh-server"
                                   and len(repo_manifest.get("images", [])) == 1
                                   and "credentials" not in repo_manifest) else "failed",
            "detail": "manifest format"}

        base_files = {"static/index.html": STATIC}
        valid = tmp / "valid.tar.gz"
        manifest = mod.build_bundle(valid, base_files, release="v0.1.0", server_image=SERVER_IMAGE)
        images = {"hh-server": manifest["images"][0]["digest"]}
        m, payload = mod.preflight(valid, expected_release="v0.1.0", expected_images=images)
        target = tmp / "installed"
        meta = mod.install(valid, target, expected_release="v0.1.0", expected_images=images)
        runtime = mod.describe_runtime(target)
        ok_ac01 = (m["release"] == "v0.1.0" and runtime["server_workloads"] == 1
                   and runtime["singleServer"] == "hh-server" and runtime["static_entry_readable"]
                   and (target / "static" / "index.html").read_bytes() == STATIC
                   and (target / "deps" / "postgres.json").is_file())
        groups["AC01"]["TEST-092-AC01 offline-import-single-server-static-entry"] = {
            "status": "passed" if ok_ac01 else "failed", "detail": "preflight and install"}
        # 重装保留既有数据
        (target / "data").mkdir(parents=True, exist_ok=True)
        (target / "data" / "state.json").write_text('{"keep": true}', encoding="utf-8")
        mod.install(valid, target, expected_release="v0.1.0", expected_images=images)
        ok_reinstall = (target / "data" / "state.json").read_text(encoding="utf-8") == '{"keep": true}'
        groups["AC01"]["TEST-092-AC01 reinstall-preserves-existing-data"] = {
            "status": "passed" if ok_reinstall else "failed", "detail": "data retained"}

        # AC02：损坏归档、缺镜像、版本不匹配、凭据拒绝
        corrupted = tmp / "corrupted.tar.gz"
        corrupted.write_bytes(b"not-a-tar-gz")
        def fails(code, path, **kw):
            try:
                mod.preflight(path, expected_release=kw.pop("expected_release", "v0.1.0"),
                              expected_images=kw.pop("expected_images", images), **kw)
            except mod.BundleError as exc:
                return exc.code == code
            return False
        groups["AC02"]["TEST-092-AC02 corrupted-archive-preflight-fails"] = {
            "status": "passed" if fails("ARCHIVE_CORRUPTED", corrupted) else "failed", "detail": "corrupt"}
        missing_image = tmp / "missing-image.tar.gz"
        def drop_image(name, data):
            if name == "images/hh-server.tar":
                return None
            if name == "manifest.json":
                return data
            return data
        # 直接删除镜像文件并保持清单签名不变，预检先报缺文件/摘要不一致
        rewrite_tar(valid, missing_image, drop_image)
        groups["AC02"]["TEST-092-AC02 missing-image-preflight-fails"] = {
            "status": "passed" if fails("FILE_LIST_MISMATCH", missing_image) or fails("MISSING_IMAGE", missing_image) else "failed",
            "detail": "missing image"}
        groups["AC02"]["TEST-092-AC02 version-mismatch-preflight-fails"] = {
            "status": "passed" if fails("VERSION_MISMATCH", valid, expected_release="v9.9.9") else "failed",
            "detail": "version mismatch"}
        # 包内无凭据：构造含口令文本的样本被拒绝，且目标未创建
        cred_target = tmp / "cred-target"
        cred_rejected = False
        try:
            mod.build_bundle(tmp / "cred.tar.gz", {"static/index.html": STATIC, "conf/app.txt": b"password=abc123"}, server_image=SERVER_IMAGE)
        except mod.BundleError as exc:
            cred_rejected = exc.code == "CREDENTIALS_FORBIDDEN"
        groups["AC02"]["TEST-092-AC02 bundle-without-credentials-only"] = {
            "status": "passed" if cred_rejected and not cred_target.exists() else "failed",
            "detail": "credential scan"}

        # AC03：越界归档、重复项、签名错误、缺依赖均在写目标前失败；重装保留数据
        traversal = tmp / "traversal.tar.gz"
        # 手工追加越界条目，保持其他条目不变
        with tarfile.open(traversal, "w:gz") as tar:
            with tarfile.open(valid, "r:gz") as src:
                for member in src.getmembers():
                    tar.addfile(member, io.BytesIO(src.extractfile(member).read()))
            evil = tarfile.TarInfo("../evil.txt")
            evil.size = 1
            tar.addfile(evil, io.BytesIO(b"x"))
        target3 = tmp / "target3"
        def install_rejects(path, code):
            try:
                mod.install(path, target3, expected_release="v0.1.0", expected_images=images)
            except mod.BundleError as exc:
                return exc.code == code and not target3.exists()
            return False
        groups["AC03"]["TEST-092-AC03 traversal-archive-rejected-before-write"] = {
            "status": "passed" if install_rejects(traversal, "PATH_TRAVERSAL") else "failed", "detail": "traversal"}

        duplicate = tmp / "duplicate.tar.gz"
        with tarfile.open(duplicate, "w:gz") as tar:
            with tarfile.open(valid, "r:gz") as src:
                for member in src.getmembers():
                    tar.addfile(member, io.BytesIO(src.extractfile(member).read()))
            info = tarfile.TarInfo("static/index.html")
            info.size = len(STATIC)
            tar.addfile(info, io.BytesIO(STATIC))
        groups["AC03"]["TEST-092-AC03 duplicate-member-rejected-before-write"] = {
            "status": "passed" if install_rejects(duplicate, "DUPLICATE_MEMBER") else "failed", "detail": "duplicate"}

        # 签名错误
        badsig = tmp / "badsig.tar.gz"
        def tamper_sig(name, data):
            if name != "manifest.json":
                return data
            obj = json.loads(data.decode("utf-8"))
            obj["signature"] = "0" * 64
            return json.dumps(obj, ensure_ascii=False).encode("utf-8")
        rewrite_tar(valid, badsig, tamper_sig)
        groups["AC03"]["TEST-092-AC03 signature-error-rejected-before-write"] = {
            "status": "passed" if install_rejects(badsig, "SIGNATURE_INVALID") else "failed", "detail": "signature"}

        # 缺依赖：改清单增加依赖但无对应文件，重新签名使签名有效，再由依赖校验拒绝
        missing_dep = tmp / "missing-dep.tar.gz"
        def add_dep(name, data):
            if name != "manifest.json":
                return data
            obj = json.loads(data.decode("utf-8"))
            obj["dependencies"] = sorted(set(obj["dependencies"] + ["redis"]))
            obj["signature"] = mod.sign_manifest(obj)
            return json.dumps(obj, ensure_ascii=False).encode("utf-8")
        rewrite_tar(valid, missing_dep, add_dep)
        groups["AC03"]["TEST-092-AC03 missing-dependency-rejected-before-write"] = {
            "status": "passed" if install_rejects(missing_dep, "MISSING_DEPENDENCY") else "failed", "detail": "dependency"}
        # 离线安装与重装（断网语义：仅使用本地归档）
        re_target = tmp / "reinstall"
        mod.install(valid, re_target, expected_release="v0.1.0", expected_images=images)
        (re_target / "data").mkdir(exist_ok=True)
        (re_target / "data" / "keep.txt").write_text("existing", encoding="utf-8")
        mod.install(valid, re_target, expected_release="v0.1.0", expected_images=images)
        groups["AC03"]["TEST-092-AC03 offline-install-and-reinstall-keeps-data"] = {
            "status": "passed" if (re_target / "data" / "keep.txt").read_text(encoding="utf-8") == "existing"
            and mod.describe_runtime(re_target)["singleServer"] == "hh-server" else "failed",
            "detail": "reinstall"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    for g in groups.values():
        for k, v in g.items():
            if v["status"] != "passed":
                errors.append(k)
    # required_checks: AC01 AC02 AC03；测试数合计 12
    ok = total == 12 and passed == total and not errors
    print(json.dumps({"task": "X02", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"X02 {passed}/{total}"}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
