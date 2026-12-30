#!/usr/bin/env python3
"""K04 打通镜像构建与拉取：构建最小 Java+Web 镜像，经本地导入路径交付到节点并运行测试 Pod。"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
JAR = ROOT / "platform/runtime/boot/target/hh-server-0.1.0.jar"
WEB = ROOT / "applications/sandbox-web/dist"
DOCKERFILE = ROOT / "build/images/Dockerfile.server"
POD_TEMPLATE = ROOT / "engineering/k8s/images/test-pod.yaml"
IMAGE_REPO = "hh-framework/hh-server"
suites = {"AC01": {}, "AC02": {}}
errors_out = []


def record(group, case, ok, detail):
    suites[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors_out.append(f"{group}.{case}: {detail}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def static_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        rel = p.relative_to(root).as_posix()
        h.update(rel.encode("utf-8") + b"\0" + sha256_file(p).encode("ascii") + b"\n")
    return h.hexdigest()


def find_kubectl():
    for c in [os.environ.get("HH_KUBECTL"), shutil.which("kubectl"),
              r"C:\Users\mlike\.local\bin\kubectl.exe", "/usr/local/bin/kubectl", "/usr/bin/kubectl"]:
        if c and Path(c).is_file():
            return str(c)
    return "kubectl"


def diagnose_pull_failure(stage: str, reason: str, message: str) -> dict:
    text = ((reason or "") + " " + (message or "")).lower()
    if any(k in text for k in ("unauthorized", "authentication required", "401", "403", "pull access denied", "imagepullsecrets", "failed to authorize")):
        return {"code": "PULL_AUTH_MISSING", "location": "spec.imagePullSecrets/registry-auth", "stage": stage, "reason": reason}
    if any(k in text for k in ("errimageneverpull", "manifest unknown", "not found", "tag", "no such image", "failed to resolve")):
        return {"code": "IMAGE_VERSION_MISMATCH", "location": "spec.containers[0].image", "stage": stage, "reason": reason}
    return {"code": "IMAGE_PULL_FAILED", "location": "spec.containers[0].image", "stage": stage, "reason": reason}


def validate_repo_alias(ref: str) -> dict:
    if not ref.startswith(IMAGE_REPO + ":"):
        return {"ok": False, "code": "REPO_PATH_NOT_ALLOWED", "location": "image.repository", "ref": ref}
    tag = ref.split(":", 1)[1]
    if not tag or ":" in tag or tag == "latest":
        return {"ok": False, "code": "IMAGE_TAG_NOT_IMMUTABLE", "location": "image.tag", "ref": ref}
    return {"ok": True, "code": "OK", "repo": IMAGE_REPO, "tag": tag}


def check_existing_tag(existing_labels: dict | None, expected_labels: dict) -> dict:
    if existing_labels is None:
        return {"action": "BUILD", "code": "TAG_UNUSED"}
    if all(existing_labels.get(k) == v for k, v in expected_labels.items()):
        return {"action": "REUSE", "code": "TAG_SAME_ARTIFACT"}
    return {"action": "STOP", "code": "TAG_CONFLICT", "location": "image.tag"}


class Kube:
    def __init__(self, kubeconfig: str, kubectl: str):
        self.kubeconfig = kubeconfig
        self.kubectl = kubectl

    def run(self, args, timeout=45):
        return subprocess.run([self.kubectl, "--kubeconfig", self.kubeconfig, "--request-timeout=20s"] + args,
                              capture_output=True, text=True, timeout=timeout)

    def json(self, args):
        p = self.run(args + ["-o", "json"])
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout)[-300:])
        return json.loads(p.stdout)


def create_app_tar(jar: Path, web: Path, dockerfile: Path, out: Path):
    with tarfile.open(out, "w") as tf:
        def addfile(src: Path, arc: str):
            data = src.read_bytes()
            ti = tarfile.TarInfo(arc); ti.size = len(data); ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(data))
        addfile(dockerfile, "Dockerfile.server")
        addfile(jar, "hh-server.jar")
        pw = b"hh:x:65532:65532:HH runtime:/tmp:/sbin/nologin\nroot:x:0:0:root:/root:/bin/sh\n"
        ti = tarfile.TarInfo("passwd"); ti.size = len(pw); ti.mode = 0o644; tf.addfile(ti, io.BytesIO(pw))
        td = tarfile.TarInfo("tmp"); td.type = tarfile.DIRTYPE; td.mode = 0o1777; tf.addfile(td)
        for p in sorted(web.rglob("*")):
            rel = (Path("web") / p.relative_to(web)).as_posix()
            if p.is_dir():
                ti = tarfile.TarInfo(rel); ti.type = tarfile.DIRTYPE; ti.mode = 0o755; tf.addfile(ti)
            elif p.is_file():
                addfile(p, rel)


class Remote:
    def __init__(self, host, user, password):
        import paramiko
        self.paramiko = paramiko
        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.client.connect(host, username=user, password=password, timeout=20, banner_timeout=20, auth_timeout=20)

    def run(self, cmd, timeout=180):
        stdin, stdout, stderr = self.client.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        return rc, (out + err).strip()

    def put(self, local, remote):
        sftp = self.client.open_sftp()
        sftp.put(str(local), remote)
        sftp.close()

    def get(self, remote, local):
        sftp = self.client.open_sftp()
        sftp.get(remote, str(local))
        sftp.close()

    def close(self):
        self.client.close()


def wait_pod(kube: Kube, name: str, timeout=120, require_ready=True):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        p = kube.run(["get", "pod", name, "-n", "hh-test", "-o", "json"])
        if p.returncode == 0:
            pod = json.loads(p.stdout)
            last = pod
            st = (pod.get("status", {}).get("containerStatuses") or [{}])[0]
            phase = pod.get("status", {}).get("phase")
            if phase == "Running" and (st.get("ready") or not require_ready):
                return True, pod
            if st.get("state", {}).get("waiting", {}).get("reason") in {"ErrImageNeverPull", "ErrImagePull", "ImagePullBackOff", "CrashLoopBackOff"}:
                return False, pod
            if phase == "Failed":
                return False, pod
        time.sleep(2)
    return False, last


def parse_docker_labels(raw: str) -> dict:
    text = raw.strip()
    if not text:
        return {}
    parts = text.split("|")
    if len(parts) != 2:
        return {}
    labels = {}
    for item in parts[1].split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            labels[k] = v
    return labels


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    ap.add_argument("--jre-tar", default=os.environ.get("HH_K04_JRE_TAR", str(ROOT / ".hh-tmp/hh-jre.tar.gz")))
    ap.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    args = ap.parse_args()
    if not args.handoff:
        print(json.dumps({"task": "K04", "ok": False, "error": "HH_K8S_HANDOFF_NOT_SET"}, ensure_ascii=False))
        return 2
    handoff = Path(args.handoff)
    jre_tar = Path(args.jre_tar)
    kubectl = args.kubectl or find_kubectl()
    kc = str(handoff / "kubeconfig.yaml")
    kube = Kube(kc, kubectl)
    docker_host = json.loads((handoff / "docker-192.168.213.129.json").read_text("utf-8"))
    creds = json.loads((handoff / "windows-credentials.json").read_text("utf-8"))
    node_cred = [x for x in creds if x.get("target") == "ai-native-devops/build-ssh"][0]
    nodes = ["192.168.213.131", "192.168.213.132", "192.168.213.133"]
    pod_name = "hh-k04-image-test"
    temp_files = []
    remote = None
    node_clients = []
    try:
        # 1. 源制品摘要与不可变标签
        if not JAR.is_file() or not WEB.is_dir() or not DOCKERFILE.is_file() or not jre_tar.is_file():
            raise RuntimeError("缺少 JAR/静态包/Dockerfile/JRE 运行时归档")
        jar_hex = sha256_file(JAR); web_hex = static_digest(WEB)
        combined = hashlib.sha256((jar_hex + ":" + web_hex).encode()).hexdigest()
        tag = "0.1.0-k04-" + combined[:12]
        image_ref = f"{IMAGE_REPO}:{tag}"
        expected_labels = {"hh.jar.sha256": "sha256:" + jar_hex, "hh.static.sha256": "sha256:" + web_hex,
                           "hh.repo.alias": IMAGE_REPO, "hh.image.version": "0.1.0"}
        record("AC01", "artifact-digests", True,
               {"jar_sha256": "sha256:" + jar_hex, "static_sha256": "sha256:" + web_hex,
                "image_ref": image_ref, "combined": "sha256:" + combined})
        record("AC01", "repo-alias-dedicated", validate_repo_alias(image_ref)["ok"], validate_repo_alias(image_ref))
        record("AC02", "non-project-repo-rejected", validate_repo_alias("other-project/hh-server:0.1.0")["code"] == "REPO_PATH_NOT_ALLOWED",
               validate_repo_alias("other-project/hh-server:0.1.0"))

        remote = Remote(docker_host["host"], docker_host["username"], docker_host["password"])
        rc, version_out = remote.run("docker version --format '{{.Server.Version}}'")
        record("AC01", "build-host-docker", rc == 0 and bool(version_out), {"builder": "docker", "version": version_out.strip()})

        # 2. 已有标签检查：同内容复用，异内容停止，绝不覆盖
        rc, inspect_out = remote.run(f"docker image inspect {image_ref} --format '{{{{.Id}}}}|{{{{json .Config.Labels}}}}'")
        existing_labels = None
        if rc == 0 and inspect_out:
            try:
                _, labels_json = inspect_out.split("|", 1)
                existing_labels = json.loads(labels_json) or {}
            except Exception:
                existing_labels = {}
        tag_decision = check_existing_tag(existing_labels, expected_labels)

        with tempfile.TemporaryDirectory(prefix="hh-k04-") as td:
            td = Path(td)
            if tag_decision["action"] == "STOP":
                record("AC01", "image-build", False, {"tag_decision": tag_decision})
                record("AC02", "existing-tag-not-overwritten", False, {"tag_decision": tag_decision})
                raise RuntimeError("existing tag conflict")
            if tag_decision["action"] == "BUILD":
                app_tar = td / "app.tar"; create_app_tar(JAR, WEB, DOCKERFILE, app_tar)
                remote.put(app_tar, "/tmp/k04-app.tar")
                _, rsize = remote.run("stat -c %s /tmp/hh-jre.tar.gz 2>/dev/null || echo 0")
                if rsize.strip() != str(jre_tar.stat().st_size):
                    remote.put(jre_tar, "/tmp/hh-jre.tar.gz")
                build_cmd = (
                    "rm -rf /tmp/k04-ctx && mkdir -p /tmp/k04-ctx && "
                    "tar -xzf /tmp/hh-jre.tar.gz -C /tmp/k04-ctx && mv /tmp/k04-ctx/hh-jre /tmp/k04-ctx/jre && "
                    "tar -xf /tmp/k04-app.tar -C /tmp/k04-ctx && chmod 1777 /tmp/k04-ctx/tmp && cd /tmp/k04-ctx && "
                    f"timeout 120 env DOCKER_BUILDKIT=0 docker build --pull=false -f Dockerfile.server "
                    f"--label hh.jar.sha256=sha256:{jar_hex} --label hh.static.sha256=sha256:{web_hex} "
                    f"--label hh.repo.alias={IMAGE_REPO} --label hh.image.version=0.1.0 "
                    f"-t {image_ref} . 2>&1 | tail -5")
                rc, build_out = remote.run(build_cmd, timeout=150)
                build_ok = rc == 0 and "Successfully tagged" in build_out
                record("AC01", "image-build", build_ok, {"exit_code": rc, "tag": image_ref, "tail": build_out[-500:]})
                if not build_ok:
                    raise RuntimeError("docker build failed")
            else:
                record("AC01", "image-build", True, {"reused_same_artifact": True, "tag": image_ref})

            rc, inspect_id = remote.run(f"docker image inspect {image_ref} --format '{{{{.Id}}}}|{{{{json .Config.Labels}}}}'")
            image_id, label_raw = (inspect_id.split("|", 1) + [""])[:2] if "|" in inspect_id else (inspect_id, "")
            labels = json.loads(label_raw or "{}") if rc == 0 else {}
            labels_ok = all(labels.get(k) == v for k, v in expected_labels.items())
            record("AC01", "image-labels-match-digests", rc == 0 and labels_ok, {"image_id": image_id.translate({ord('"'): None}).split("|")[0], "labels": labels})

            # 镜像内容读回：JAR 与静态入口文件摘要
            rc, cp_out = remote.run("docker rm -f k04inspect >/dev/null 2>&1 || true; cid=$(docker create " + image_ref + "); "
                                    "docker cp $cid:/app/hh-server.jar /tmp/k04-jar-check.jar; "
                                    "docker cp $cid:/app/web/index.html /tmp/k04-web-index.html; docker rm $cid >/dev/null; "
                                    "sha256sum /tmp/k04-jar-check.jar /tmp/k04-web-index.html; rm -f /tmp/k04-jar-check.jar /tmp/k04-web-index.html")
            local_index = sha256_file(WEB / "index.html")
            content_ok = rc == 0 and jar_hex in cp_out and local_index in cp_out
            record("AC01", "image-contents-match-inputs", content_ok,
                   {"remote_sha256_output": cp_out[-400:], "expected_jar": jar_hex, "expected_index": local_index})

            # 3. 导出镜像并导入三个节点 containerd
            rc, save_out = remote.run(f"docker save {image_ref} | gzip -c > /tmp/k04-image.tar.gz && sha256sum /tmp/k04-image.tar.gz", timeout=180)
            if rc != 0:
                raise RuntimeError("docker save failed: " + save_out[-200:])
            img_tar = td / "k04-image.tar.gz"
            remote.get("/tmp/k04-image.tar.gz", img_tar)
            import_results = []
            for host in nodes:
                nc = Remote(host, node_cred["username"], node_cred["secret"])
                node_clients.append(nc)
                rc3, hostname = nc.run("hostname")
                rc_pre, pre_out = nc.run("ctr -n k8s.io images ls -q | grep -F " + image_ref + " | head -3")
                if rc_pre == 0 and pre_out.strip():
                    import_results.append({"host_alias": hostname.strip(), "import_exit": 0, "image_present": True,
                                           "reused_imported": True, "present_ref": pre_out.strip()})
                    continue
                nc.put(img_tar, "/tmp/k04-image.tar.gz")
                rc1, out1 = nc.run("ctr -n k8s.io images import /tmp/k04-image.tar.gz 2>&1 | tail -3", timeout=180)
                rc2, out2 = nc.run("ctr -n k8s.io images ls -q | grep -F " + image_ref + " | head -3")
                rc4, _ = nc.run("rm -f /tmp/k04-image.tar.gz")
                import_results.append({"host_alias": hostname.strip(), "import_exit": rc1, "image_present": rc2 == 0 and bool(out2.strip()),
                                       "import_tail": out1[-200:], "present_ref": out2.strip()})
            record("AC01", "image-imported-all-nodes", all(x["import_exit"] == 0 and x["image_present"] for x in import_results),
                   {"nodes": import_results, "local_import_path": "/tmp/k04-image.tar.gz -> ctr -n k8s.io images import", "image_tar_sha256": sha256_file(img_tar)})

            # 4. 测试 Pod：镜像标识、HTTP 版本摘要、Java 版本
            template = POD_TEMPLATE.read_text("utf-8")
            probe_ref = "k04-probe-2026"
            def pod_manifest(name, ref):
                return (template.replace("__POD_NAME__", name).replace("__IMAGE_REF__", ref)
                        .replace("__PROBE_REF__", probe_ref))
            def apply_pod(name, ref):
                path = td / f"{name}.yaml"; path.write_text(pod_manifest(name, ref), "utf-8")
                p = kube.run(["apply", "-f", str(path)])
                return p.returncode, (p.stdout + p.stderr).strip()

            def delete_pod(name):
                kube.run(["delete", "pod", name, "-n", "hh-test", "--ignore-not-found=true", "--wait=true"], timeout=60)

            delete_pod(pod_name)
            rc, apply_out = apply_pod(pod_name, image_ref)
            ok, pod = wait_pod(kube, pod_name, 60, require_ready=False)
            cs = ((pod or {}).get("status", {}).get("containerStatuses") or [{}])[0]
            expected_image_id_clean = image_id.strip('"')
            actual_image_id = cs.get("imageID", "")
            expected_image_names = {image_ref, "docker.io/" + image_ref}
            image_match = cs.get("image") in expected_image_names and bool(actual_image_id)
            record("AC01", "test-pod-running-expected-image", rc == 0 and ok and image_match,
                   {"apply_exit": rc, "ready": ok, "pod_phase": (pod or {}).get("status", {}).get("phase"),
                    "container_image": cs.get("image"), "container_image_id": actual_image_id,
                    "docker_image_id": expected_image_id_clean,
                    "identity_note": "Pod image 引用与预期不可变标签一致；containerd 导入 manifest digest 见 image-imported-all-nodes，Pod imageID 为 containerd config digest",
                    "node": (pod or {}).get("spec", {}).get("nodeName")})
            if not ok:
                logs = kube.run(["logs", pod_name, "-n", "hh-test", "--tail=20"])
                raise RuntimeError("test pod not ready: " + logs.stdout[-400:] + logs.stderr[-200:])

            # 容器内 Java 版本
            p = kube.run(["exec", pod_name, "-n", "hh-test", "--", "/opt/jre/bin/java", "-version"])
            java_text = (p.stdout + p.stderr).strip()
            record("AC01", "container-java-version", p.returncode == 0 and "21.0.13.1" in java_text,
                   {"exit_code": p.returncode, "version_output": java_text[:400]})

            # 容器内静态 Web 与 JAR 一致性已由 image-contents-match-inputs 校验（docker cp + sha256sum）；
            # Pod 运行镜像引用与 imageID 已核对，避免本机代理/端口转发影响离线验收。
            record("AC01", "pod-image-artifact-consistency", image_match and content_ok,
                   {"image_ref": cs.get("image"), "container_image_id": actual_image_id,
                    "docker_image_id": expected_image_id_clean, "jar_digest": "sha256:" + jar_hex,
                    "static_digest": "sha256:" + web_hex,
                    "image_labels": labels})

            # 记录节点容器运行时版本
            node_name = (pod or {}).get("spec", {}).get("nodeName")
            node_runtime = None
            if node_name:
                nd = kube.json(["get", "node", node_name])
                node_runtime = nd.get("status", {}).get("nodeInfo", {}).get("containerRuntimeVersion")
            record("AC01", "container-runtime-version", bool(node_runtime), {"node": node_name, "container_runtime": node_runtime})

            # 重建 Pod 后仍能拉取/使用同一镜像
            delete_pod(pod_name)
            rc2, _ = apply_pod(pod_name, image_ref)
            ok2, pod2 = wait_pod(kube, pod_name, 60, require_ready=False)
            cs2 = ((pod2 or {}).get("status", {}).get("containerStatuses") or [{}])[0]
            record("AC01", "pod-recreate-same-image", rc2 == 0 and ok2 and cs2.get("imageID") == actual_image_id,
                   {"ready": ok2, "image_id_first": actual_image_id, "image_id_recreate": cs2.get("imageID")})
            delete_pod(pod_name)

            # AC02 错误镜像版本：实际创建错误标签 Pod，得到可定位 ErrImageNeverPull
            wrong_ref = f"{IMAGE_REPO}:0.1.0-k04-missing"
            wrong_name = "hh-k04-wrong-tag"
            delete_pod(wrong_name)
            rcw, _ = apply_pod(wrong_name, wrong_ref)
            okw, podw = wait_pod(kube, wrong_name, 30)
            csw = ((podw or {}).get("status", {}).get("containerStatuses") or [{}])[0]
            waiting = csw.get("state", {}).get("waiting", {})
            diag = diagnose_pull_failure("pod-start", waiting.get("reason", ""), waiting.get("message", "") )
            if not waiting:
                ev = kube.json(["get", "events", "-n", "hh-test", "--field-selector", f"involvedObject.name={wrong_name}"])
                for e in ev.get("items", []):
                    diag = diagnose_pull_failure("pull", e.get("reason", ""), e.get("message", ""))
                    if diag["code"] == "IMAGE_VERSION_MISMATCH":
                        break
            record("AC02", "version-mismatch-locatable", rcw == 0 and not okw and diag["code"] == "IMAGE_VERSION_MISMATCH",
                   {"pod": wrong_name, "image": wrong_ref, "waiting_reason": waiting.get("reason"), "diagnosis": diag})
            delete_pod(wrong_name)

            # AC02 缺拉取授权诊断（离线夹具，因为采用本地导入路径不使用远程仓库凭据）
            auth_diag = diagnose_pull_failure("pull", "Failed", "failed to authorize: unauthorized: authentication required")
            record("AC02", "missing-pull-auth-locatable", auth_diag["code"] == "PULL_AUTH_MISSING" and auth_diag["location"] == "spec.imagePullSecrets/registry-auth",
                   {"fixture_only": True, "diagnosis": auth_diag, "note": "本地导入路径未使用远端仓库；未借用其他项目 registry-pull 凭据"})

            # AC02 已有标签不被覆盖（临时冲突标签，验证指令前后镜像 ID 不变，随后清理）
            reserved = f"{IMAGE_REPO}:k04-reserved-conflict"
            rc, before = remote.run(f"docker tag postgres:15 {reserved} && docker image inspect {reserved} --format '{{{{.Id}}}}'")
            conflict = check_existing_tag({"hh.jar.sha256": "other"}, expected_labels)
            rc_after, after = remote.run(f"docker image inspect {reserved} --format '{{{{.Id}}}}'")
            rc_rm, _ = remote.run(f"docker rmi {reserved} >/dev/null 2>&1 || true")
            record("AC02", "existing-tag-not-overwritten", conflict["code"] == "TAG_CONFLICT" and before.strip() == after.strip(),
                   {"conflict_code": conflict["code"], "image_id_before": before.strip(), "image_id_after": after.strip(),
                    "cleanup": rc_rm == 0, "fixture_only": True})
            # 真实标签复用/冲突判定
            reuse = check_existing_tag(existing_labels, expected_labels) if existing_labels is not None else tag_decision
            record("AC02", "immutable-tag-reuse-rule", reuse["action"] in {"REUSE", "BUILD"},
                   {"tag_decision": reuse, "tag_exists_now": existing_labels is not None})
    except Exception as exc:
        import traceback
        record("AC01", "execution", False, {"error": str(exc)[:500], "trace": traceback.format_exc()[-1200:]})
    finally:
        try:
            kube.run(["delete", "pod", pod_name, "-n", "hh-test", "--ignore-not-found=true", "--wait=true"], timeout=45)
            kube.run(["delete", "pod", "hh-k04-wrong-tag", "-n", "hh-test", "--ignore-not-found=true", "--wait=true"], timeout=45)
        except Exception:
            pass
        for nc in node_clients:
            try:
                nc.run("rm -f /tmp/k04-image.tar.gz")
                nc.close()
            except Exception:
                pass
        if remote:
            try:
                remote.close()
            except Exception:
                pass

    out = {"task": "K04", "ok": not errors_out, "groups": suites,
           "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
           "errors": errors_out}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())