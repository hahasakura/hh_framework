import React from "react";
import { canViewCertificate, certificateState, exportRedacted, previewReplacement, STATUS_LABELS } from "./certificatesModel.mjs";
import "./certificates.css";

/**
 * PAGE-028 证书引用：只展示授权引用、到期状态与关联入口，仅本地测试证书替换预览。
 * 不展示私钥，不修改真实 DNS，不申请公网证书。
 */
export default function CertificatePage({ actor, certificates = [], domains = [], targetEnv = "dev", nowMs = Date.now(), candidate = null }) {
  const visible = certificates.filter((cert) => canViewCertificate(actor, cert));
  const rows = visible.map((cert) => {
    const state = certificateState(cert, cert.domains || domains, nowMs);
    const preview = candidate ? previewReplacement(cert, candidate, { domains: cert.domains || domains, targetEnv, nowMs }) : null;
    const exported = exportRedacted(cert, cert.logs || []);
    return { cert, state, preview, exported };
  });
  return (
    <main className="hh-certs" aria-label="Studio 证书引用（只读）">
      <header className="hh-certs__header">
        <h1>证书引用</h1>
        <p role="status">仅展示本地测试证书元数据 · 不展示私钥 · 不修改真实 DNS</p>
      </header>
      {rows.length === 0 && <p className="hh-certs__empty">无权限或暂无已授权的证书引用</p>}
      <ul className="hh-certs__list">
        {rows.map(({ cert, state, preview }) => (
          <li key={cert.reference} className="hh-certs__item">
            <h2>{cert.reference} <span className={`hh-certs__badge hh-certs__badge--${state.status}`}>{STATUS_LABELS[state.status] ?? "元数据无效"}</span></h2>
            <dl>
              <dt>环境</dt><dd>{cert.env ?? "未知"}</dd>
              <dt>域名</dt><dd>{Array.isArray(cert.domains) ? cert.domains.join("、") : "未知"}</dd>
              <dt>有效期至</dt><dd>{cert.notAfter ?? "未知"}</dd>
              <dt>受影响入口</dt><dd>{state.affectedTargets.length ? state.affectedTargets.join("、") : "无"}</dd>
              <dt>关联入口</dt><dd>{Array.isArray(cert.targets) && cert.targets.length ? cert.targets.map((t) => t.name || t.host || "未知").join("、") : "未关联"}</dd>
            </dl>
            {preview && (
              <p role="note" className={preview.accepted ? "hh-certs__preview--ok" : "hh-certs__preview--reject"}>
                替换预览：{preview.accepted ? "本地测试证书预览通过（不修改 DNS）" : `已拒绝（${preview.code}），保留此前有效引用`}
              </p>
            )}
          </li>
        ))}
      </ul>
    </main>
  );
}
