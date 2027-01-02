import React from "react";
import { evaluateCandidate, CHAIN_KINDS } from "./provenanceModel.mjs";

/**
 * W52 Studio 发行来源视图（只读）：串联源码修订、工作区锁、后端镜像、静态制品、
 * 迁移脚本与发行锁，逐项标注来源、摘要与兼容性。来源不明、制品缺失、同标签异摘要
 * 或离线包未核实时候选不可选；页面不提供构建、发布或任何业务写入入口。
 */
const STATUS_LABELS = {
  verified: "已核验",
  locked: "已锁定",
  drift: "摘要漂移",
  incompatible: "兼容性不一致",
  missing: "缺失",
  unknown: "未核实",
};

export default function ProvenancePage({ input }: { input: Record<string, unknown> }) {
  const view = evaluateCandidate(input);
  const candidateLabel = view.selectable ? "候选可选" : "候选不可选";
  return (
    <main className="hh-provenance" aria-label="发行来源视图（只读）">
      <header className="hh-provenance__header">
        <h1>发行来源视图</h1>
        <p role="status">只读视图 · 候选状态：{candidateLabel}</p>
      </header>

      <section aria-labelledby="source-title">
        <h2 id="source-title">源码修订</h2>
        <dl>
          <dt>修订引用</dt><dd>{view.sourceRevision.ref ?? "未知"}</dd>
          <dt>修订摘要</dt><dd>{view.sourceRevision.digest ?? "未知"}</dd>
          <dt>来源</dt><dd>{view.sourceRevision.source ?? "未知"}</dd>
        </dl>
        <p>兼容性：{view.compatibility.note}（运行时 {view.compatibility.imageRuntime ?? "未知"}）</p>
      </section>

      <section aria-labelledby="chain-title">
        <h2 id="chain-title">来源与摘要链</h2>
        <ul className="hh-provenance__chain">
          {view.chain.map((entry) => (
            <li key={entry.kind} className={`hh-provenance__entry hh-provenance__entry--${entry.status}`}>
              <h3>{entry.label} <span>{STATUS_LABELS[entry.status] ?? "未知"}</span></h3>
              <dl>
                <dt>来源</dt><dd>{entry.source ?? "未知"}</dd>
                <dt>摘要</dt><dd>{entry.digest ?? "未知"}</dd>
                {entry.tag && (<><dt>标签</dt><dd>{entry.tag}</dd></>)}
              </dl>
            </li>
          ))}
        </ul>
      </section>

      {view.blockingIssues.length > 0 && (
        <section aria-labelledby="issues-title">
          <h2 id="issues-title">不可用原因与缺失项</h2>
          <ul>
            {view.blockingIssues.map((issue) => (
              <li key={`${issue.code}-${issue.pointer}`}>
                {issue.code} · {issue.message}
              </li>
            ))}
          </ul>
          <p>缺失/存疑项：{view.missingItems.join("、") || "无"}</p>
        </section>
      )}

      <p className="hh-provenance__note">{view.verificationNote}</p>
      <p className="hh-provenance__boundary">
        本地契约夹具验证；现场 UI 联调与真实集群制品核对尚待独立复核。
        链路顺序：{CHAIN_KINDS.join(" → ")}
      </p>
    </main>
  );
}
