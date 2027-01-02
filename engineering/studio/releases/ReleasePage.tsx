import React from "react";
import { blockExpandBatch, canViewRelease, evaluateRelease, RELEASE_LABELS } from "./releaseModel.mjs";
import "./releases.css";

/**
 * PAGE-029 发布面板：有发布身份且计划/目标摘要一致时调用获准 CLI；否则只读。
 * 不持有集群管理员权限，不直接连接集群，重试只查原 CLI 回执。
 */
export default function ReleasePage({ plan, actor, context, cli, candidateBatch = null, nowMs = Date.now() }) {
  const [status, setStatus] = React.useState(null);
  const [pending, setPending] = React.useState(false);
  const canView = canViewRelease(actor);
  const decision = evaluateRelease(plan, actor, context, nowMs);
  const expansion = candidateBatch ? blockExpandBatch(context, candidateBatch, nowMs) : null;
  const onExecute = () => {
    if (pending || !decision.allowed) return;
    setPending(true);
    try {
      const result = evaluateRelease(plan, actor, context, nowMs).allowed
        ? (typeof cli?.apply === "function"
          ? { code: "SUBMITTED_TO_APPROVED_CLI", readOnly: false }
          : { code: "APPROVED_CLI_REQUIRED", readOnly: true })
        : { code: decision.reasons[0], readOnly: true };
      setStatus(result);
    } finally {
      setPending(false);
    }
  };
  if (!canView) return <main className="hh-releases" aria-label="Studio 发布面板"><p role="status">无权限：无法查看发布面板</p></main>;
  return (
    <main className="hh-releases" aria-label="Studio 发布面板">
      <header className="hh-releases__header">
        <h1>发布面板</h1>
        <p role="status">只通过获准 CLI 执行 · 不持有集群管理员权限</p>
      </header>
      <dl className="hh-releases__summary">
        <dt>计划版本</dt><dd>{plan?.version ?? "未知"}</dd>
        <dt>计划摘要</dt><dd>{plan?.planDigest ?? "未知"}</dd>
        <dt>授权状态</dt><dd>{decision.allowed ? "已授权测试空间" : `只读（${decision.reasons.join("、")}）`}</dd>
        <dt>实际运行版本</dt><dd>{context?.observed?.runningVersion ?? "未知"}</dd>
      </dl>
      {!decision.allowed && <p className="hh-releases__readonly">当前仅可查看：无授权、计划漂移、授权过期或观测未知时禁止执行</p>}
      <button type="button" onClick={onExecute} disabled={!decision.allowed || pending} aria-disabled={!decision.allowed || pending}>
        {pending ? "提交中" : "通过获准 CLI 执行"}
      </button>
      {status && <p role="note">{RELEASE_LABELS[status.code] ?? status.code}</p>}
      {expansion && !expansion.expanded && (
        <p className="hh-releases__readonly">扩批已阻止：{expansion.reasons.join("、")}</p>
      )}
    </main>
  );
}
