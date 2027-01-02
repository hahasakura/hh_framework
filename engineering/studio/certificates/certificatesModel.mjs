// X04 证书引用只读模型：只处理证书元数据与域名覆盖，不持有私钥、不修改真实 DNS。
const SECRET_KEY = /(private[_-]?key|password|passwd|token|secret|credential|kubeconfig|pem)$/i;
const SECRET_VALUE = /-----BEGIN [A-Z ]*PRIVATE KEY-----/;

export function redact(value) {
  if (Array.isArray(value)) return value.map(redact);
  if (value && typeof value === "object") {
    const out = {};
    for (const [k, v] of Object.entries(value)) out[k] = SECRET_KEY.test(k) ? "[REDACTED]" : redact(v);
    return out;
  }
  if (typeof value === "string") return SECRET_VALUE.test(value) ? "[REDACTED]" : value;
  return value;
}

export function domainMatches(pattern, domain) {
  if (!pattern || !domain) return false;
  const p = String(pattern).toLowerCase();
  const d = String(domain).toLowerCase();
  if (p === d) return true;
  if (p.startsWith("*.")) {
    const suffix = p.slice(1);
    return d.endsWith(suffix) && d.length > suffix.length && !d.slice(0, -suffix.length).includes(".");
  }
  return false;
}

export function coversDomains(cert, domains) {
  const patterns = Array.isArray(cert.domains) ? cert.domains : [];
  return (domains || []).every((domain) => patterns.some((pattern) => domainMatches(pattern, domain)));
}

/** 到期、尚未生效、域名不符、正常四类状态，附受影响目标入口范围。 */
export function certificateState(cert, domains, nowMs) {
  const notAfter = Date.parse(cert?.notAfter || "");
  const notBefore = Date.parse(cert?.notBefore || "");
  if (!Number.isFinite(notAfter) || !Number.isFinite(notBefore)) {
    return { status: "invalid", affectedTargets: [], reason: "INVALID_METADATA" };
  }
  if (nowMs > notAfter) return { status: "expired", affectedTargets: [...(domains || [])], reason: "EXPIRED" };
  if (nowMs < notBefore) return { status: "not_yet_valid", affectedTargets: [...(domains || [])], reason: "NOT_YET_VALID" };
  if (!coversDomains(cert, domains)) {
    const missing = (domains || []).filter((d) => !(cert.domains || []).some((p) => domainMatches(p, d)));
    return { status: "domain_mismatch", affectedTargets: missing, reason: "DOMAIN_NOT_COVERED" };
  }
  return { status: "valid", affectedTargets: [], reason: "OK" };
}

/** 预览替换：仅本地测试证书；跨环境、误绑域名、读取私钥一律拒绝，失败保留此前有效引用。 */
export function previewReplacement(current, candidate, { domains = [], targetEnv, nowMs }) {
  const base = current ? { reference: current.reference, env: current.env, version: current.version } : null;
  if (!candidate || typeof candidate !== "object") {
    return { accepted: false, code: "CANDIDATE_INVALID", keptReference: base, affectedTargets: [] };
  }
  if (SECRET_VALUE.test(String(candidate.privateKey || candidate.pem || ""))) {
    return { accepted: false, code: "PRIVATE_KEY_FORBIDDEN", keptReference: base, affectedTargets: [] };
  }
  if (candidate.env && targetEnv && candidate.env !== targetEnv) {
    return { accepted: false, code: "CROSS_ENV_REFERENCE", keptReference: base, affectedTargets: [] };
  }
  if (current && current.env && targetEnv && current.env !== targetEnv) {
    return { accepted: false, code: "CROSS_ENV_REFERENCE", keptReference: base, affectedTargets: [] };
  }
  if (!coversDomains(candidate, domains)) {
    return { accepted: false, code: "DOMAIN_MISMATCH", keptReference: base, affectedTargets: domains };
  }
  const state = certificateState(candidate, domains, nowMs);
  if (state.status !== "valid") {
    return { accepted: false, code: state.reason, keptReference: base, affectedTargets: state.affectedTargets };
  }
  return {
    accepted: true, code: "PREVIEW_OK", keptReference: base,
    nextReference: { reference: candidate.reference, env: candidate.env, version: candidate.version, domains: [...candidate.domains] },
    affectedTargets: (candidate.targets || []).map((t) => ({ ...t })),
    localOnly: true, dnsChanged: false,
  };
}

export function canViewCertificate(actor, cert) {
  if (!actor || !cert) return false;
  if (!Array.isArray(actor.tenants) || !actor.tenants.includes(cert.tenantId)) return false;
  return Array.isArray(cert.authorizedRoles) && cert.authorizedRoles.some((r) => (actor.roles || []).includes(r));
}

export function exportRedacted(cert, logs = []) {
  const safeCert = redact(cert || {});
  delete safeCert.privateKey;
  delete safeCert.pem;
  const safeLogs = logs.map((line) => redact(String(line)));
  return { certificate: safeCert, logs: safeLogs };
}

export const STATUS_LABELS = {
  valid: "正常", expired: "已到期", not_yet_valid: "尚未生效",
  domain_mismatch: "域名不符", invalid: "元数据无效",
};
