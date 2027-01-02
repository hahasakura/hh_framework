// W52 发行来源视图模型：串联源码修订、工作区锁、后端镜像、静态制品、迁移脚本与发行锁。
// 仅消费授权投影或合成离线夹具；不提供构建、发布或任何业务写入入口。
// 来源不明、制品缺失、同标签异摘要或离线包未核实的候选一律禁用，并指向具体缺失/冲突项。

export const CHAIN_KINDS = [
  "workspace_lock",
  "backend_image",
  "static_artifact",
  "migration",
  "release_lock",
  "offline_package",
];

const LABELS = {
  workspace_lock: "工作区锁",
  backend_image: "后端镜像",
  static_artifact: "静态制品",
  migration: "迁移脚本",
  release_lock: "发行锁",
  offline_package: "离线包",
};

const DIGEST_RE = /^[0-9a-f]{16,}$/;

function digestOk(digest) {
  return typeof digest === "string" && DIGEST_RE.test(digest);
}

function releaseLockLinks() {
  return ["source_revision", "workspace_lock", "backend_image", "static_artifact", "migration"];
}

function normalizeEntry(kind, raw, context) {
  const entry = {
    kind,
    label: LABELS[kind],
    present: raw?.present !== false,
    source: raw?.source ?? null,
    digest: raw?.digest ?? null,
    verified: raw?.verified === true,
    compatible: true,
    linkedTo: [],
    status: "unknown",
    issues: [],
  };
  if (kind === "release_lock") entry.linkedTo = releaseLockLinks();
  if (kind === "backend_image") entry.tag = raw?.tag ?? null;

  if (!entry.present) {
    entry.status = "missing";
    entry.issues.push("MISSING_ARTIFACT");
    return entry;
  }
  if (!entry.source) entry.issues.push("MISSING_SOURCE");
  if (!digestOk(entry.digest)) entry.issues.push("MISSING_DIGEST");
  if (kind === "backend_image") {
    const observed = Array.isArray(raw?.observedDigests) ? raw.observedDigests : [];
    const distinct = [...new Set(observed.filter(Boolean))];
    if (distinct.length > 1) entry.issues.push("SAME_TAG_DIFFERENT_DIGEST");
    entry.observedDigests = distinct;
  }
  if (kind === "offline_package" && entry.present && !entry.verified) {
    entry.issues.push("OFFLINE_PACKAGE_UNVERIFIED");
  }
  if (kind === "backend_image" && context.compatibility) {
    entry.compatible = raw?.runtime === context.compatibility.requireRuntime;
    if (!entry.compatible) entry.issues.push("COMPATIBILITY_MISMATCH");
  }
  if (entry.issues.includes("SAME_TAG_DIFFERENT_DIGEST")) entry.status = "drift";
  else if (!entry.verified) entry.status = "unknown";
  else if (!entry.compatible) entry.status = "incompatible";
  else if (kind === "release_lock") entry.status = "locked";
  else entry.status = "verified";
  return entry;
}

function buildIssue(entry, code, context) {
  const issue = { code, pointer: entry.kind, message: "" };
  if (code === "MISSING_ARTIFACT") issue.message = `${entry.label}缺失，候选不可用`;
  if (code === "MISSING_SOURCE") issue.message = `${entry.label}缺少来源标注`;
  if (code === "MISSING_DIGEST") issue.message = `${entry.label}缺少可核对摘要`;
  if (code === "SAME_TAG_DIFFERENT_DIGEST") {
    issue.tag = entry.tag;
    issue.digests = entry.observedDigests;
    issue.message = `镜像标签 ${entry.tag} 存在多个摘要，同标签异摘要不可选`;
  }
  if (code === "OFFLINE_PACKAGE_UNVERIFIED") issue.message = "离线包未核实，候选不可用";
  if (code === "COMPATIBILITY_MISMATCH") issue.message = "运行时兼容性与基线不一致";
  if (context?.reasons) context.reasons.push(issue.message);
  return issue;
}

/**
 * 由源码修订、锁和制品索引计算发行来源视图。
 * 输入为授权投影/合成夹具；返回只读视图，不包含任何构建或发布动作。
 */
export function evaluateCandidate(input) {
  const source = input?.sourceRevision ?? {};
  const compatibility = {
    requireRuntime: input?.compatibility?.requireRuntime ?? null,
    imageRuntime: input?.compatibility?.imageRuntime ?? null,
  };
  compatibility.compatible = compatibility.requireRuntime != null
    && compatibility.requireRuntime === compatibility.imageRuntime;
  compatibility.runtime = compatibility.imageRuntime;
  compatibility.note = compatibility.compatible
    ? "运行时与基线一致"
    : "运行时与基线不一致，需复核兼容性";

  const context = { compatibility, reasons: [] };
  const rawChain = {
    workspace_lock: input?.workspaceLock,
    backend_image: input?.backendImage,
    static_artifact: input?.staticArtifact,
    migration: input?.migration,
    release_lock: input?.releaseLock,
    offline_package: input?.offlinePackage,
  };
  const chain = CHAIN_KINDS.map((kind) => normalizeEntry(kind, rawChain[kind], context));

  const blockingCodes = new Set([
    "MISSING_ARTIFACT", "MISSING_SOURCE", "MISSING_DIGEST",
    "SAME_TAG_DIFFERENT_DIGEST", "OFFLINE_PACKAGE_UNVERIFIED",
  ]);
  const blockingIssues = [];
  const missingItems = [];
  for (const entry of chain) {
    for (const code of entry.issues) {
      if (blockingCodes.has(code)) blockingIssues.push(buildIssue(entry, code, context));
    }
    if (entry.issues.includes("MISSING_ARTIFACT")) missingItems.push(entry.kind);
    if (entry.issues.includes("MISSING_SOURCE") || entry.issues.includes("MISSING_DIGEST")) {
      missingItems.push(entry.kind);
    }
  }

  const build = {
    success: input?.build?.success === true,
    deliveryVerified: input?.build?.deliveryVerified === true,
  };
  const deliveryVerified = build.deliveryVerified
    && blockingIssues.length === 0
    && chain.every((e) => e.present && e.verified && e.compatible);
  const selectable = deliveryVerified && chain.every(
    (e) => e.status === "verified" || e.status === "locked");
  const verificationNote = deliveryVerified
    ? "工作区锁、镜像、静态制品、迁移与发行锁逐项核对通过，交付已核验。"
    : "构建成功不能替代交付核验：需逐项核对来源、摘要与制品后再标记交付已核验。";

  return {
    sourceRevision: {
      ref: source.ref ?? null,
      digest: source.digest ?? null,
      source: source.source ?? null,
    },
    compatibility,
    build,
    chain,
    blockingIssues,
    missingItems: [...new Set(missingItems)],
    deliveryVerified,
    selectable,
    verificationNote,
    actions: [],
    writable: false,
    boundary: {
      testedBoundary: "local-contract-fixture",
      claimsLiveUiVerified: false,
      pendingJointChecks: ["现场 UI 联调", "真实集群制品核对"],
    },
  };
}

// ---------- 合成夹具（离线、脱敏；不引用真实凭据） ----------

const HASH_A = "a1b2c3d4e5f60718293a4b5c6d7e8f90112233445566778899aabbccddeeff0011";
const HASH_B = "f0e1d2c3b4a5968778695a4b3c2d1e0f091827364556aabbccddeeff0011223344";

function baseInput(overrides = {}) {
  return {
    sourceRevision: { ref: "main@a1b20001", digest: HASH_A, source: "git" },
    compatibility: { requireRuntime: "java21", imageRuntime: "java21" },
    build: { success: true, deliveryVerified: true },
    workspaceLock: { digest: HASH_A, source: "workspace-lock", verified: true },
    backendImage: {
      tag: "hh-server:v0.4.0", digest: HASH_A, source: "pipeline",
      runtime: "java21", verified: true, observedDigests: [HASH_A],
    },
    staticArtifact: { entry: "index.html", digest: HASH_A, source: "pipeline", present: true, verified: true },
    migration: { digest: HASH_A, source: "migration-log", verified: true },
    releaseLock: { digest: HASH_A, source: "release-lock", verified: true, status: "locked" },
    offlinePackage: { present: true, verified: true, digest: HASH_A, source: "offline-bundle" },
    ...overrides,
  };
}

export function validCandidate() {
  return baseInput();
}

export function sameTagConflict() {
  return baseInput({
    backendImage: {
      tag: "hh-server:v0.4.0", digest: HASH_A, source: "pipeline",
      runtime: "java21", verified: true, observedDigests: [HASH_A, HASH_B],
    },
  });
}

export function missingStaticArtifact() {
  return baseInput({
    staticArtifact: { entry: "index.html", digest: null, source: null, present: false, verified: false },
  });
}

export function unverifiedOfflinePackage() {
  return baseInput({
    offlinePackage: { present: true, verified: false, digest: null, source: null },
  });
}

export function incompleteSources() {
  return baseInput({
    workspaceLock: { digest: null, source: null, verified: false },
  });
}

export function buildSuccessOnly() {
  return baseInput({
    build: { success: true, deliveryVerified: false },
    workspaceLock: { digest: HASH_A, source: "workspace-lock", verified: false },
    backendImage: {
      tag: "hh-server:v0.4.0", digest: HASH_A, source: "pipeline",
      runtime: "java21", verified: false, observedDigests: [HASH_A],
    },
    staticArtifact: { entry: "index.html", digest: HASH_A, source: "pipeline", present: true, verified: false },
    migration: { digest: HASH_A, source: "migration-log", verified: false },
    releaseLock: { digest: HASH_A, source: "release-lock", verified: false, status: "locked" },
    offlinePackage: { present: true, verified: false, digest: null, source: null },
  });
}

export function combinedUnavailable() {
  return baseInput({
    backendImage: {
      tag: "hh-server:v0.4.0", digest: HASH_A, source: "pipeline",
      runtime: "java21", verified: true, observedDigests: [HASH_A, HASH_B],
    },
    staticArtifact: { entry: "index.html", digest: null, source: null, present: false, verified: false },
    offlinePackage: { present: true, verified: false, digest: null, source: null },
  });
}
