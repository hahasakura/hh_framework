#!/usr/bin/env python3
"""每 10 分钟外部巡检脚本：只读核对仓库、计划检查与 GitHub PR/Issue 状态。

- 默认本地模式：额外运行 local_ready.py，并检测 3 分钟内是否有并发写入。
- CI 模式（--skip-local）：不读取本地证据（.hh-evidence 被 gitignore），只做远端与仓库检查。
- 本脚本只读，不提交、不推送、不创建或修改 PR/Issue、不写业务数据。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONCURRENT_WINDOW_SECONDS = 180


def run(command: list[str], cwd: Path, timeout: int = 300) -> tuple[int, str, str]:
    """执行只读命令并返回退出码与输出。"""
    try:
        proc = subprocess.run(
            command, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def git(root: Path, *args: str) -> tuple[int, str]:
    code, out, err = run(["git", *args], root, timeout=60)
    return code, (out or err).strip()


def detect_concurrent_writes(root: Path, now: float) -> list[str]:
    """检查未提交改动中最近 3 分钟内被修改的文件。"""
    code, out = git(root, "status", "--porcelain")
    if code != 0:
        return []
    recent: list[str] = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        path_text = line[3:].strip().strip('"')
        if " -> " in path_text:
            path_text = path_text.split(" -> ")[-1].strip().strip('"')
        path = root / path_text
        try:
            if path.is_file() and now - path.stat().st_mtime <= CONCURRENT_WINDOW_SECONDS:
                recent.append(path_text)
        except OSError:
            continue
    return recent


def local_checks(root: Path, now: float) -> dict:
    """本地只读检查：git 状态、并发写入、local_ready、plan check 与 docs check。"""
    result: dict = {"git": {}, "checks": {}, "concurrent": []}
    for key, args in (
        ("status", ("status", "--short")),
        ("branch", ("branch", "--show-current")),
        ("log", ("log", "--oneline", "-6")),
    ):
        _, text = git(root, *args)
        result["git"][key] = text
    result["concurrent"] = detect_concurrent_writes(root, now)
    for key, command in (
        ("local_ready", [sys.executable, "-B", "engineering/local_ready.py"]),
        ("plan_check", [sys.executable, "docs/plan/plan.py", "check"]),
        ("docs_check", [sys.executable, "-B", "docs/check_docs.py"]),
    ):
        code, out, err = run(command, root)
        result["checks"][key] = {
            "exit_code": code,
            "summary": " | ".join(line.strip() for line in (out + "\n" + err).splitlines() if line.strip())[-600:],
        }
    return result


def api_get(url: str, token: str, timeout: int = 30):
    """只读 GitHub API GET，返回 (状态码, 解析后的 JSON 或错误文本)。"""
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "User-Agent": "hh-auto-inspect",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")[:300]
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return 0, str(exc)


def github_checks(repo: str, token: str | None, now: float) -> dict:
    """只读检查未关闭 PR、Issue 与 main 的 CI 状态。"""
    result: dict = {"available": bool(token), "pulls": [], "issues": [], "main": {}, "errors": []}
    if not token:
        result["errors"].append("未提供 GITHUB_TOKEN，跳过远端检查")
        return result
    base = "https://api.github.com/repos/" + repo

    status, pulls = api_get(base + "/pulls?state=open&per_page=100", token)
    if status != 200 or not isinstance(pulls, list):
        result["errors"].append(f"读取未关闭 PR 失败：{status} {pulls}")
        pulls = []
    for pull in pulls:
        number = pull.get("number")
        head = pull.get("head") or {}
        head_sha = head.get("sha", "")
        detail_status, detail = api_get(f"{base}/pulls/{number}", token)
        detail = detail if detail_status == 200 and isinstance(detail, dict) else pull
        compare_status, compare = api_get(f"{base}/compare/{pull.get('base', {}).get('ref', 'main')}...{head_sha}", token)
        behind = compare.get("behind_by") if compare_status == 200 and isinstance(compare, dict) else None
        ahead = compare.get("ahead_by") if compare_status == 200 and isinstance(compare, dict) else None
        checks_status, checks = api_get(f"{base}/commits/{head_sha}/check-runs?per_page=100", token)
        runs = checks.get("check_runs", []) if checks_status == 200 and isinstance(checks, dict) else []
        summary = {"success": 0, "failure": 0, "pending": 0}
        failed: list[str] = []
        for item in runs:
            state = item.get("conclusion") if item.get("status") == "completed" else "pending"
            if state == "success":
                summary["success"] += 1
            elif state in ("failure", "cancelled", "timed_out", "action_required"):
                summary["failure"] += 1
                failed.append(str(item.get("name", "unknown")))
            else:
                summary["pending"] += 1
        reviews_status, reviews = api_get(f"{base}/pulls/{number}/reviews?per_page=100", token)
        review_comments_status, review_comments = api_get(f"{base}/pulls/{number}/comments?per_page=100", token)
        comments_status, comments = api_get(f"{base}/issues/{number}/comments?per_page=100", token)
        result["pulls"].append({
            "number": number,
            "title": pull.get("title", ""),
            "head": head.get("ref", ""),
            "base": (pull.get("base") or {}).get("ref", ""),
            "draft": bool(pull.get("draft")),
            "mergeable": detail.get("mergeable"),
            "mergeable_state": detail.get("mergeable_state"),
            "ahead_by": ahead,
            "behind_by": behind,
            "reviews": len(reviews) if reviews_status == 200 and isinstance(reviews, list) else None,
            "review_comments": len(review_comments) if review_comments_status == 200 and isinstance(review_comments, list) else None,
            "issue_comments": len(comments) if comments_status == 200 and isinstance(comments, list) else None,
            "checks": summary,
            "failed_checks": failed,
            "url": pull.get("html_url", ""),
        })

    issues_status, issues = api_get(base + "/issues?state=open&per_page=100", token)
    if issues_status == 200 and isinstance(issues, list):
        for issue in issues:
            if issue.get("pull_request"):
                continue
            result["issues"].append({
                "number": issue.get("number"),
                "title": issue.get("title", ""),
                "comments": issue.get("comments", 0),
                "labels": [label.get("name") for label in issue.get("labels", []) if isinstance(label, dict)],
                "updated_at": issue.get("updated_at", ""),
            })
    else:
        result["errors"].append(f"读取未关闭 Issue 失败：{issues_status} {issues}")

    main_status, main_sha = api_get(base + "/commits/main", token)
    if main_status == 200 and isinstance(main_sha, dict):
        sha = main_sha.get("sha", "")
        runs_status, runs = api_get(f"{base}/commits/{sha}/check-runs?per_page=100", token)
        runs_list = runs.get("check_runs", []) if runs_status == 200 and isinstance(runs, dict) else []
        result["main"] = {
            "sha": sha[:8],
            "message": (main_sha.get("commit") or {}).get("message", "").splitlines()[0],
            "checks": {
                "total": len(runs_list),
                "failed": [item.get("name") for item in runs_list if item.get("status") == "completed" and item.get("conclusion") != "success"],
                "pending": [item.get("name") for item in runs_list if item.get("status") != "completed"],
            },
        }
    else:
        result["errors"].append(f"读取 main 失败：{main_status} {main_sha}")
    return result


def render(local: dict | None, github: dict, now: float) -> str:
    """生成中文 Markdown 巡检报告。"""
    stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    lines = ["# hh_framework 自动巡检报告", "", f"生成时间：{stamp}", ""]
    if local is not None:
        lines += ["## 本地状态", ""]
        lines.append(f"- 当前分支：{local['git'].get('branch') or '（detached）'}")
        status = local["git"].get("status") or "（干净）"
        lines += ["- 未提交改动：", "```text", status, "```"]
        lines += ["- 最近提交：", "```text", local["git"].get("log") or "（无）", "```"]
        if local["concurrent"]:
            lines.append("- 并发写入检测：最近 3 分钟内有文件被修改（" + "、".join(local["concurrent"][:5]) + "），本轮只读")
        else:
            lines.append("- 并发写入检测：最近 3 分钟无文件被修改")
        for key, label in (("local_ready", "local_ready"), ("plan_check", "plan check"), ("docs_check", "docs check")):
            row = local["checks"].get(key, {})
            lines.append(f"- {label}：退出码 {row.get('exit_code')}，{row.get('summary', '')}")
        lines.append("")
    lines += ["## GitHub PR 与 Issue", ""]
    if not github["available"]:
        lines.append("- 未配置令牌，未执行远端检查")
    for pull in github["pulls"]:
        lines.append(
            f"- PR #{pull['number']} {pull['title']}（{pull['head']} → {pull['base']}）："
            f"mergeable={pull['mergeable']} / {pull['mergeable_state']}，落后 {pull['behind_by']}、领先 {pull['ahead_by']}，"
            f"CI 成功 {pull['checks']['success']} / 失败 {pull['checks']['failure']} / 进行中 {pull['checks']['pending']}，"
            f"评审 {pull['reviews']}、评审评论 {pull['review_comments']}、普通评论 {pull['issue_comments']}。{pull['url']}"
        )
        if pull["failed_checks"]:
            lines.append("  - 失败检查：" + "、".join(pull["failed_checks"]))
    if not github["pulls"]:
        lines.append("- 无未关闭 PR")
    lines.append("")
    lines.append("### 未关闭 Issue")
    for issue in github["issues"]:
        lines.append(f"- #{issue['number']} {issue['title']}（评论 {issue['comments']}，更新于 {issue['updated_at']}）")
    if not github["issues"]:
        lines.append("- 无未关闭 Issue")
    lines.append("")
    main = github.get("main") or {}
    if main:
        lines.append(
            f"### main\n- {main.get('sha')} {main.get('message')}：检查 {main.get('checks', {}).get('total', 0)} 项，"
            f"失败 {main.get('checks', {}).get('failed') or '无'}，进行中 {main.get('checks', {}).get('pending') or '无'}"
        )
    for error in github.get("errors", []):
        lines.append(f"- 远端检查提示：{error}")
    lines += ["", "> 本报告只读生成，不登记签收、不创建分支或 PR；AI 实施与签收仍由受控流程处理。", ""]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="hh_framework 只读巡检（可由外部定时器或 CI 触发）")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "hahasakura/hh_framework"))
    parser.add_argument("--skip-local", action="store_true", help="CI 模式：跳过本地证据与本地文件检查")
    parser.add_argument("--output", default="", help="报告输出路径；留空只打印")
    args = parser.parse_args(argv)

    now = time.time()
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    local = None if args.skip_local else local_checks(ROOT, now)
    github = github_checks(args.repo, token, now)
    report = render(local, github, now)
    print(report)
    if args.output:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
