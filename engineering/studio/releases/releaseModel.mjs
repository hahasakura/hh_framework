// X05 Studio 发布面板模型：仅通过获准单一 CLI 适配器执行，摘要漂移/无授权/过期授权/观测未知一律阻止。
const SECRET_VALUE = /(kubeconfig|cluster-admin|BEGIN [A-Z ]*PRIVATE KEY|password|token|secret)\s*[:=]?\s*\S*/i;

export function redact(value) {
  if (Array.isArray(value)) return value.map(redact);
  if (value && typeof value === "object") {
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      out[k] = /(kubeconfig|cluster[_-]?admin|private[_-]?key|password|token|secret|credential)/i.test(k) ? "[REDACTED]" : redact(v);
    }
    return out;
  }
  if (typeof value === "string") return SECRET_VALUE.test(value) ? "[REDACTED]" : value;
  return value;
}

export function canViewRelease(actor) {
  return Boolean(actor && (Array.isArray(actor.roles) || typeof actor.roles === "string") && actor.id);
}

/** 允许执行的唯一条件：发布身份 + 授权测试空间 + 未过期授权 + 计划/目标摘要一致 + 观测已知。 */
export function evaluateRelease(plan, actor, context, nowMs) {
  const reasons = [];
  const roles = actor?.roles || [];
  if (!actor?.id || !roles.includes("release-operator")) reasons.push("NO_RELEASE_IDENTITY");
  if (!actor?.tenants?.includes(context?.testTenant)) reasons.push("TEST_SPACE_NOT_AUTHORIZED");
  const authExpires = Date.parse(context?.authorizationExpiresAt || "");
  if (!Number.isFinite(authExpires) || nowMs > authExpires) reasons.push("AUTHORIZATION_EXPIRED");
  if (!plan?.planDigest || !context?.expectedPlanDigest || plan.planDigest !== context.expectedPlanDigest) reasons.push("PLAN_DIGEST_MISMATCH");
  if (!plan?.targetDigest || !context?.expectedTargetDigest || plan.targetDigest !== context.expectedTargetDigest) reasons.push("TARGET_DIGEST_MISMATCH");
  if (!context?.observed || context.observed.status === "unknown" || context.observed.runningVersion == null) reasons.push("OBSERVATION_UNKNOWN");
  if (context?.clusterAdmin === true || plan?.clusterAdmin === true) reasons.push("CLUSTER_ADMIN_FORBIDDEN");
  return { allowed: reasons.length === 0, reasons, readOnly: reasons.length > 0 };
}

export function executeRelease(plan, actor, context, cli, nowMs) {
  if (!cli || typeof cli.apply !== "function" || typeof cli.queryReceipt !== "function") {
    return { executed: false, code: "APPROVED_CLI_REQUIRED", readOnly: true };
  }
  if (context?.lastReceiptKey) {
    // 重试先查原回执，不重复执行
    const receipt = cli.queryReceipt(context.lastReceiptKey);
    return { executed: false, code: "RETRY_QUERY_EXISTING_RECEIPT", receipt, readOnly: false };
  }
  const decision = evaluateRelease(plan, actor, context, nowMs);
  if (!decision.allowed) return { executed: false, code: decision.reasons[0], reasons: decision.reasons, readOnly: true };
  const receipt = cli.apply({
    planDigest: plan.planDigest, targetDigest: plan.targetDigest, tenant: context.testTenant,
    version: plan.version, idempotencyKey: context.idempotencyKey,
  });
  const running = cli.observeVersion ? cli.observeVersion(receipt.key) : receipt.runningVersion;
  return {
    executed: true, code: running === plan.version && receipt.version === plan.version ? "RELEASED" : "VERSION_MISMATCH",
    receipt, uiVersion: plan.version, cliVersion: receipt.version, runningVersion: running,
    readOnly: false, adminChannelUsed: false,
  };
}

export function blockExpandBatch(context, candidateBatch, nowMs) {
  const reasons = [];
  if (candidateBatch?.planDigest !== context?.expectedPlanDigest) reasons.push("PLAN_DIGEST_CHANGED");
  if (candidateBatch?.targetDigest !== context?.expectedTargetDigest) reasons.push("TARGET_DIGEST_CHANGED");
  if (!Number.isFinite(Date.parse(context?.authorizationExpiresAt || "")) || nowMs > Date.parse(context.authorizationExpiresAt)) reasons.push("AUTHORIZATION_EXPIRED");
  if (!context?.observed || context.observed.status === "unknown" || context.observed.runningVersion == null) reasons.push("OBSERVATION_UNKNOWN");
  if (reasons.length > 0) return { expanded: false, reasons };
  return { expanded: true, reasons: [], batch: [...(candidateBatch.items || [])] };
}

export const RELEASE_LABELS = { RELEASED: "已完成", VERSION_MISMATCH: "版本不一致", NO_RELEASE_IDENTITY: "无发布身份（只读）" };
