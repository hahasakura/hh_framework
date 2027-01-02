// W05 报告适配与隔离：只读快照、字段白名单、脱敏投影、时效分区与上下文代次校验。
// 仅处理合成/脱敏报告；不连接集群、不启动业务服务、不写业务表、不改变授权。
// 在线/离线入口都只消费已登记字段；未知格式、旧代次响应和同引用冲突均隔离。

export const ADAPTER_KIND = "hh-studio-report-adapter";
export const SNAPSHOT_KIND = "StudioReadonlySnapshot";
export const ADAPTER_VERSION = "1.0";
export const SUPPORTED_MAJOR = "1";
export const BOUNDARY = "local-contract-fixture";
export const PAGE = { pageId: "PAGE-027", components: ["CMP-007", "CMP-009"], mode: "read-only-snapshot" };

const SENSITIVE_KEY = /(password|passwd|pwd|token|secret|api[_-]?key|private[_-]?key|credential|authorization|kubeconfig)/i;
const SELF_CLAIM_KEYS = new Set(["source_trusted", "sanitized", "trusted", "permissions", "permission"]);
const VALUE_PATTERNS = [
  ["CREDENTIAL_URL", /[a-z][a-z0-9+.-]*:\/\/[^/\s:@]+:[^/\s@]+@/i],
  ["PRIVATE_KEY", /-----BEGIN [A-Z ]*PRIVATE KEY-----/],
  ["BEARER_TOKEN", /\bBearer\s+[A-Za-z0-9._-]{12,}/i],
  ["INLINE_CREDENTIAL", /(?:password|passwd|pwd|token|secret|api[_-]?key)\s*[:=]\s*[^\s,;]{4,}/i],
];
const IDENTITY_KEYS = ["workspaceId", "appId", "env", "clusterUid", "namespace", "subject", "authorizedPartition"];
const CONTEXT_FIELDS = ["workspaceId", "appId", "env", "clusterUid", "namespace", "subject", "authorizedPartition", "generation"];
const ROOT_FIELDS = new Set([
  "schemaVersion", "reportId", "reportRef", "capturedAt", "observedAt", "expiresAt", "context",
  "workspace", "application", "summary", "totals", "sections", "items", "records", "evidence",
]);
const OBJECT_SCHEMAS = {
  context: new Set(CONTEXT_FIELDS),
  workspace: new Set(["workspaceId", "projectId", "name", "frameworkVersion", "lockVersion", "locked", "reportTime", "snapshotMode"]),
  application: new Set(["appId", "name", "env", "status"]),
  summary: new Set(["total", "ready", "warning", "failed", "text", "label"]),
  totals: new Set(["total", "ready", "warning", "failed", "instances", "applications", "current", "history"]),
};
const ITEM_FIELDS = new Set(["id", "label", "value", "status", "source", "observedAt", "expiresAt", "digest", "keys", "evidenceRef"]);
const SECTION_FIELDS = new Set(["id", "title", "status", "summary", "items", "evidenceRef", "observedAt", "expiresAt"]);
const RECORD_FIELDS = new Set(["ref", "label", "value", "status", "source", "observedAt"]);
const EVIDENCE_FIELDS = new Set(["ref", "kind", "digest", "purpose", "observedAt"]);

type JsonValue = null | boolean | number | string | JsonValue[] | { [key: string]: JsonValue };

export interface StudioContext {
  workspaceId: string | null;
  appId: string | null;
  env: string | null;
  clusterUid: string | null;
  namespace: string | null;
  subject: string | null;
  authorizedPartition: string | null;
  generation: number | null;
  scopes?: string[];
}

export interface AdapterOptions {
  context?: StudioContext | Record<string, any> | null;
  now?: string | number | Date | null;
  offline?: boolean;
  serviceAvailable?: boolean;
}

type RedactionLog = {
  removedFields: Array<{ path: string; reason: string }>;
  replacedValues: Array<{ path: string; reason: string }>;
};

/**
 * 规范化对象并生成稳定字符串（仅用于本地内容指纹与比较，不导出原值）。
 */
function stableStringify(value: any): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value === undefined ? null : value);
  if (Array.isArray(value)) return "[" + value.map((item) => stableStringify(item)).join(",") + "]";
  const keys = Object.keys(value).filter((k) => value[k] !== undefined).sort();
  return "{" + keys.map((k) => JSON.stringify(k) + ":" + stableStringify(value[k])).join(",") + "}";
}

/** 纯同步 FNV-1a 64 内容指纹，避免前端依赖 Node 内置模块；不用于口令或密钥存储。 */
function fingerprintOf(value: any): string {
  const text = typeof value === "string" ? value : stableStringify(value);
  const bytes = typeof TextEncoder !== "undefined" ? new TextEncoder().encode(text) : null;
  let hash = 0xcbf29ce484222325n;
  const prime = 0x100000001b3n;
  if (bytes) {
    for (const byte of bytes) {
      hash ^= BigInt(byte);
      hash = BigInt.asUintN(64, hash * prime);
    }
  } else {
    for (let i = 0; i < text.length; i += 1) {
      hash ^= BigInt(text.charCodeAt(i) & 0xff);
      hash = BigInt.asUintN(64, hash * prime);
    }
  }
  return "fnv1a64:" + hash.toString(16).padStart(16, "0");
}

function isPlainObject(value: any): boolean {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function cloneJson<T>(value: T): T {
  if (value === undefined) return value;
  return JSON.parse(JSON.stringify(value));
}

function normalizeContext(raw: any): StudioContext {
  const source = isPlainObject(raw) ? raw : {};
  const text = (value: any): string | null => {
    if (value === null || value === undefined) return null;
    if (typeof value === "string") return value.length ? value : null;
    if (typeof value === "number" && Number.isFinite(value)) return String(value);
    return null;
  };
  const genRaw = source.generation ?? source.contextGeneration;
  const genNum = typeof genRaw === "number" ? genRaw : Number(genRaw);
  const generation = Number.isInteger(genNum) && genNum >= 1 ? genNum : 1;
  return {
    workspaceId: text(source.workspaceId ?? source.workspace_id),
    appId: text(source.appId ?? source.app_id),
    env: text(source.env),
    clusterUid: text(source.clusterUid ?? source.cluster_uid),
    namespace: text(source.namespace),
    subject: text(source.subject),
    authorizedPartition: text(source.authorizedPartition ?? source.authorized_partition ?? source.tenant),
    generation,
  };
}

function contextIdentity(ctx: StudioContext): Record<string, string | null> {
  const identity: Record<string, string | null> = {};
  for (const key of IDENTITY_KEYS) identity[key] = (ctx as any)[key] ?? null;
  return identity;
}

function contextFingerprint(ctx: StudioContext): string {
  return fingerprintOf(contextIdentity(ctx));
}

function normalizeNow(now: any): { ms: number; iso: string } | null {
  if (now === null || now === undefined) return null;
  let ms = NaN;
  if (now instanceof Date) ms = now.getTime();
  else if (typeof now === "number") ms = now;
  else if (typeof now === "string" && now.trim()) ms = Date.parse(now.trim());
  if (!Number.isFinite(ms)) return null;
  return { ms, iso: new Date(ms).toISOString() };
}

function parseTime(value: any): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (value instanceof Date) return Number.isFinite(value.getTime()) ? value.getTime() : null;
  if (typeof value !== "string" || !value.trim()) return null;
  const ms = Date.parse(value.trim());
  return Number.isFinite(ms) ? ms : null;
}

function emptyRedaction(): Record<string, any> {
  return {
    removedFields: [],
    replacedValues: [],
    rulesApplied: [],
    rawValuesExported: false,
    receiptId: fingerprintOf({ removedFields: [], replacedValues: [] }),
  };
}

function addRemoval(log: RedactionLog, path: string, reason: string): void {
  log.removedFields.push({ path, reason });
}

function addReplacement(log: RedactionLog, path: string, reason: string): void {
  log.replacedValues.push({ path, reason });
}

function projectScalar(value: any, path: string, log: RedactionLog): JsonValue | undefined {
  if (typeof value === "string") {
    for (const [reason, pattern] of VALUE_PATTERNS) {
      if ((pattern as RegExp).test(value)) {
        addReplacement(log, path, reason as string);
        return "[REDACTED]";
      }
    }
    return value;
  }
  if (value === null || typeof value === "number" || typeof value === "boolean") return value;
  addRemoval(log, path, "INVALID_FIELD_TYPE");
  return undefined;
}

function projectObject(value: any, schema: Set<string>, path: string, log: RedactionLog): Record<string, any> | undefined {
  if (!isPlainObject(value)) {
    addRemoval(log, path, "INVALID_FIELD_TYPE");
    return undefined;
  }
  const out: Record<string, any> = {};
  for (const [key, item] of Object.entries(value)) {
    const childPath = path ? `${path}.${key}` : key;
    if (SENSITIVE_KEY.test(key)) {
      addRemoval(log, childPath, "SENSITIVE_KEY");
      continue;
    }
    if (SELF_CLAIM_KEYS.has(key)) {
      addRemoval(log, childPath, "SELF_CLAIM_IGNORED");
      continue;
    }
    if (!schema.has(key)) {
      addRemoval(log, childPath, "NOT_ALLOWLISTED");
      continue;
    }
    if (key === "items" && Array.isArray(item)) {
      out[key] = projectArrayOfSchema(item, ITEM_FIELDS, childPath, log);
      continue;
    }
    const projected = projectScalar(item, childPath, log);
    if (projected !== undefined) out[key] = projected;
  }
  return out;
}

function projectArrayOfSchema(value: any[], schema: Set<string>, path: string, log: RedactionLog): any[] {
  const out: any[] = [];
  value.forEach((item, index) => {
    const childPath = `${path}[${index}]`;
    const projected = projectObject(item, schema, childPath, log);
    if (projected !== undefined) out.push(projected);
  });
  return out;
}

function projectReport(input: Record<string, any>, log: RedactionLog): Record<string, any> {
  const out: Record<string, any> = {};
  for (const [key, value] of Object.entries(input)) {
    if (SENSITIVE_KEY.test(key)) {
      addRemoval(log, key, "SENSITIVE_KEY");
      continue;
    }
    if (SELF_CLAIM_KEYS.has(key)) {
      addRemoval(log, key, "SELF_CLAIM_IGNORED");
      continue;
    }
    if (!ROOT_FIELDS.has(key)) {
      addRemoval(log, key, "NOT_ALLOWLISTED");
      continue;
    }
    if (OBJECT_SCHEMAS[key]) {
      const projected = projectObject(value, OBJECT_SCHEMAS[key], key, log);
      if (projected !== undefined) out[key] = projected;
      continue;
    }
    if (key === "sections" || key === "items" || key === "records" || key === "evidence") {
      if (!Array.isArray(value)) {
        addRemoval(log, key, "INVALID_FIELD_TYPE");
        continue;
      }
      const schema = key === "sections" ? SECTION_FIELDS
        : key === "items" ? ITEM_FIELDS
        : key === "records" ? RECORD_FIELDS : EVIDENCE_FIELDS;
      out[key] = projectArrayOfSchema(value, schema, key, log);
      continue;
    }
    const projected = projectScalar(value, key, log);
    if (projected !== undefined) out[key] = projected;
  }
  return out;
}

function redactionReceipt(log: RedactionLog): Record<string, any> {
  const removedFields = log.removedFields.map((item) => ({ path: item.path, reason: item.reason }));
  const replacedValues = log.replacedValues.map((item) => ({ path: item.path, reason: item.reason }));
  const rulesApplied = [...new Set([...removedFields, ...replacedValues].map((item) => item.reason))].sort();
  return {
    removedFields,
    replacedValues,
    rulesApplied,
    rawValuesExported: false,
    receiptId: fingerprintOf({ removedFields, replacedValues }),
  };
}

function checkFormat(report: any): Record<string, any> {
  if (!isPlainObject(report)) {
    return { ok: false, status: "invalid_format", errorCode: "INVALID_FORMAT", errorMessage: "报告格式错误：根节点必须为对象" };
  }
  const version = report.schemaVersion ?? report.formatVersion;
  if (typeof version !== "string" || !/^[0-9]+(?:\.[0-9]+)*$/.test(version)) {
    return { ok: false, status: "invalid_format", errorCode: "INVALID_FORMAT", errorMessage: "报告格式错误：缺少或非法 schemaVersion" };
  }
  const major = version.split(".")[0];
  if (major !== SUPPORTED_MAJOR) {
    return {
      ok: false,
      status: "unsupported_version",
      errorCode: "UNKNOWN_MAJOR_VERSION",
      requestedVersion: version,
      supportedMajor: SUPPORTED_MAJOR,
      errorMessage: `未知主版本 ${version}：仅支持主版本 ${SUPPORTED_MAJOR}`,
    };
  }
  return { ok: true, requestedVersion: version };
}

/** 时效分区：到期上界立即转历史，缺可信时间标未知，不显示“刚刚核验”。 */
export function evaluateFreshness(report: any, now: any): Record<string, any> {
  const nowInfo = normalizeNow(now);
  const rawCaptured = report?.capturedAt ?? report?.observedAt ?? report?.workspace?.reportTime ?? null;
  const rawExpires = report?.expiresAt ?? report?.validUntil ?? null;
  const capturedMs = parseTime(rawCaptured);
  const expiresMs = parseTime(rawExpires);
  const base = {
    evaluatedAt: nowInfo ? nowInfo.iso : null,
    capturedAt: typeof rawCaptured === "string" ? rawCaptured : (rawCaptured == null ? null : String(rawCaptured)),
    expiresAt: typeof rawExpires === "string" ? rawExpires : (rawExpires == null ? null : String(rawExpires)),
    readable: true,
    current: false,
    realtime: false,
    historical: false,
    boundary: "expiresAt-exclusive-upper",
  };
  if (!nowInfo) {
    return { ...base, state: "unknown", reason: "NO_TRUSTED_TIME", label: "时间未知" };
  }
  if (capturedMs === null || expiresMs === null) {
    return { ...base, state: "unknown", reason: "MISSING_VALIDITY_TIME", label: "时间未知" };
  }
  if (expiresMs < capturedMs) {
    return { ...base, state: "unknown", reason: "INVALID_VALIDITY_WINDOW", label: "时间未知" };
  }
  if (nowInfo.ms >= expiresMs) {
    const reason = nowInfo.ms === expiresMs ? "EXPIRED_AT_BOUNDARY" : "EXPIRED_AFTER_BOUNDARY";
    return {
      ...base, state: "history", reason, label: "历史快照（已过期）",
      readable: true, current: false, historical: true,
      historyStateAt: nowInfo.iso,
    };
  }
  if (nowInfo.ms < capturedMs) {
    return { ...base, state: "unknown", reason: "EVALUATED_BEFORE_CAPTURE", label: "时间未知" };
  }
  return { ...base, state: "current", reason: "WITHIN_VALIDITY_WINDOW", label: "当前有效快照", current: true };
}

function baseResult(): Record<string, any> {
  return {
    kind: SNAPSHOT_KIND,
    task: "W05",
    adapterKind: ADAPTER_KIND,
    adapterVersion: ADAPTER_VERSION,
    readOnly: true,
    writable: false,
    actions: [],
    page: { ...PAGE },
    boundary: {
      testedBoundary: BOUNDARY,
      claimsLiveUiVerified: false,
      note: "本地契约夹具与合成脱敏报告；未连接集群或验证现场界面",
    },
  };
}

function formatErrorResult(format: Record<string, any>, now: any): Record<string, any> {
  const normalizedNow = normalizeNow(now);
  return {
    ...baseResult(),
    status: format.status,
    errorCode: format.errorCode,
    errorMessage: format.errorMessage,
    guidance: format.status === "unsupported_version"
      ? `未知报告主版本 ${format.requestedVersion}：拒绝解析，不显示快照`
      : "报告格式错误：拒绝解析，不显示快照",
    format: { requestedVersion: format.requestedVersion ?? null, supportedMajor: SUPPORTED_MAJOR, accepted: false },
    supportedMajor: SUPPORTED_MAJOR,
    reportMeta: null,
    snapshot: null,
    totals: null,
    context: null,
    contextGeneration: { valid: null, checked: false },
    freshness: {
      state: "unavailable", reason: format.errorCode, evaluatedAt: normalizedNow ? normalizedNow.iso : null,
      capturedAt: null, expiresAt: null, readable: false, current: false, realtime: false, historical: false,
      label: "格式不可用",
    },
    redaction: emptyRedaction(),
  };
}

function emptyResult(now: any): Record<string, any> {
  const normalizedNow = normalizeNow(now);
  return {
    ...baseResult(),
    status: "empty",
    errorCode: null,
    errorMessage: null,
    guidance: "暂无获准快照：请从获准工作区清单或脱敏快照进入，并获取报告",
    format: null,
    reportMeta: null,
    snapshot: null,
    totals: null,
    context: null,
    contextGeneration: { valid: null, checked: false },
    freshness: {
      state: "unavailable", reason: "NO_SNAPSHOT", evaluatedAt: normalizedNow ? normalizedNow.iso : null,
      capturedAt: null, expiresAt: null, readable: true, current: false, realtime: false, historical: false,
      label: "空工作区",
    },
    redaction: emptyRedaction(),
  };
}

function discardedResult(code: string, message: string, now: any, extra: Record<string, any> = {}): Record<string, any> {
  const normalizedNow = normalizeNow(now);
  return {
    ...baseResult(),
    status: "discarded",
    errorCode: code,
    errorMessage: message,
    discarded: true,
    guidance: "结果已丢弃：不展示正文、合计或受限详情",
    format: extra.format ?? null,
    reportMeta: null,
    snapshot: null,
    totals: null,
    context: extra.context ?? null,
    contextGeneration: extra.contextGeneration ?? { valid: false, checked: true },
    freshness: {
      state: "unavailable", reason: code, evaluatedAt: normalizedNow ? normalizedNow.iso : null,
      capturedAt: null, expiresAt: null, readable: false, current: false, realtime: false, historical: false,
      label: "结果已丢弃",
    },
    redaction: emptyRedaction(),
  };
}

/**
 * 适配报告：当前上下文、报告版本和判定时刻 → 只读快照。
 * 严格按字段白名单投影与脱敏；未知格式拒绝；上下文/代次不符丢弃；无副作用。
 */
export function adaptReport(report: any, options: AdapterOptions = {}): Record<string, any> {
  const now = options.now;
  if (report === null || report === undefined) return emptyResult(now);
  if (!isPlainObject(report)) {
    return formatErrorResult({ status: "invalid_format", errorCode: "INVALID_FORMAT", errorMessage: "报告格式错误：根节点必须为对象" }, now);
  }
  const format = checkFormat(report);
  if (!format.ok) return formatErrorResult(format, now);

  const expectedContext = options.context ? normalizeContext(options.context) : null;
  let receivedContext: StudioContext | null = null;
  let contextGeneration: Record<string, any> = { valid: null, checked: false };
  if (expectedContext) {
    if (!isPlainObject(report.context)) {
      return discardedResult("CONTEXT_MISMATCH", "报告缺少上下文，不能确认属于当前目标", now, {
        contextGeneration: { valid: false, checked: true, reason: "MISSING_REPORT_CONTEXT" },
      });
    }
    receivedContext = normalizeContext(report.context);
    const expectedFp = contextFingerprint(expectedContext);
    const receivedFp = contextFingerprint(receivedContext);
    const identityMatch = expectedFp === receivedFp;
    const generationMatch = receivedContext.generation === expectedContext.generation;
    contextGeneration = {
      checked: true,
      valid: identityMatch && generationMatch,
      expected: expectedContext.generation,
      received: receivedContext.generation,
      expectedFingerprint: expectedFp,
      receivedFingerprint: receivedFp,
      identityMatch,
      generationMatch,
    };
    if (!identityMatch) {
      return discardedResult("CONTEXT_MISMATCH", "报告上下文与当前工作区/应用/目标不符，迟到结果已丢弃", now, {
        contextGeneration,
        format: { requestedVersion: format.requestedVersion, supportedMajor: SUPPORTED_MAJOR, accepted: true },
      });
    }
    if (!generationMatch) {
      return discardedResult("CONTEXT_GENERATION_MISMATCH", "报告上下文代次与当前代次不符，结果已丢弃", now, {
        contextGeneration,
        format: { requestedVersion: format.requestedVersion, supportedMajor: SUPPORTED_MAJOR, accepted: true },
      });
    }
  }

  const log: RedactionLog = { removedFields: [], replacedValues: [] };
  const projected = projectReport(report, log);
  const redaction = redactionReceipt(log);
  const freshness = evaluateFreshness(projected, now);
  const status = freshness.state === "current" ? "current"
    : freshness.state === "history" ? "history" : "unknown";
  const reportMeta = {
    reportId: typeof projected.reportId === "string" ? projected.reportId : null,
    reportRef: typeof projected.reportRef === "string" ? projected.reportRef : null,
    capturedAt: typeof projected.capturedAt === "string" ? projected.capturedAt : null,
    expiresAt: typeof projected.expiresAt === "string" ? projected.expiresAt : null,
    contentFingerprint: fingerprintOf(report),
  };
  const contextValue = expectedContext || (isPlainObject(projected.context) ? normalizeContext(projected.context) : null);
  const snapshot = cloneJson(projected);
  const totals = isPlainObject(snapshot.totals) ? cloneJson(snapshot.totals) : null;
  const guidance = status === "history"
    ? "历史快照可读：到达有效期上界后已标记过期，不作为实时状态"
    : status === "unknown"
      ? "时效未知：缺少可信时间或有效期，仅只读展示，不显示为刚刚核验"
      : "当前有效只读快照：仅展示获准字段，不提供写操作";
  const result: Record<string, any> = {
    ...baseResult(),
    status,
    errorCode: null,
    errorMessage: null,
    guidance,
    format: { requestedVersion: format.requestedVersion, supportedMajor: SUPPORTED_MAJOR, accepted: true },
    reportMeta,
    context: contextValue,
    contextGeneration,
    snapshot,
    totals,
    freshness,
    redaction,
  };
  result.snapshotDigest = fingerprintOf({ snapshot, freshness, context: contextValue, contextGeneration });
  return result;
}

function benignForbiddenView(): Record<string, any> {
  return {
    status: "forbidden",
    errorCode: "NO_READ_PERMISSION",
    guidance: "读取权限已撤销：正文与合计已清空",
    snapshot: null,
    totals: null,
    freshness: null,
    format: null,
    reportMeta: null,
    contextGeneration: { valid: false, checked: true },
    readOnly: true,
    writable: false,
    actions: [],
    page: { ...PAGE },
    boundary: { testedBoundary: BOUNDARY, claimsLiveUiVerified: false },
  };
}

function conflictResult(adapted: Record<string, any>, conflict: Record<string, any>): Record<string, any> {
  return {
    ...baseResult(),
    status: "conflict",
    errorCode: "SAME_REFERENCE_CONFLICT",
    errorMessage: "同一引用出现不同内容，已隔离且不覆盖当前快照",
    quarantined: true,
    guidance: "同引用异内容已隔离：保留当前有效快照，冲突仅记录引用与内容指纹",
    format: adapted.format,
    reportMeta: adapted.reportMeta,
    context: adapted.context,
    contextGeneration: adapted.contextGeneration,
    snapshot: null,
    totals: null,
    freshness: adapted.freshness,
    redaction: adapted.redaction,
    conflict,
  };
}

/**
 * 报告会话：维护当前上下文代次、请求时序、访问记录、清屏记录与同引用冲突隔离。
 * 只做本地只读适配，不发起网络/业务请求，不改变授权；撤销读取权后立即清屏。
 */
export class ReportSession {
  context: StudioContext;
  generation: number;
  scopes: string[];
  permissionRevoked: boolean;
  offline: boolean;
  serviceAvailable: boolean;
  defaultNow: any;
  sequence: number;
  requestCounter: number;
  timeline: Array<Record<string, any>>;
  accessRecords: Array<Record<string, any>>;
  clearLog: Array<Record<string, any>>;
  conflictQueue: Array<Record<string, any>>;
  referenceIndex: Map<string, Record<string, any>>;
  activeResult: Record<string, any> | null;
  activeStatus: string;

  constructor(options: { context?: any; now?: any; offline?: boolean; serviceAvailable?: boolean } = {}) {
    const ctx = normalizeContext(options.context);
    const scopes = Array.isArray(options.context?.scopes)
      ? options.context.scopes.filter((s: any) => typeof s === "string") : ["studio:read"];
    this.context = { ...ctx, generation: ctx.generation ?? 1 };
    this.generation = this.context.generation;
    this.scopes = scopes;
    this.permissionRevoked = false;
    this.offline = options.offline !== false;
    this.serviceAvailable = options.serviceAvailable === true;
    this.defaultNow = options.now ?? null;
    this.sequence = 0;
    this.requestCounter = 0;
    this.timeline = [];
    this.accessRecords = [];
    this.clearLog = [];
    this.conflictQueue = [];
    this.referenceIndex = new Map();
    this.activeResult = null;
    this.activeStatus = "empty";
  }

  private canRead(): boolean {
    return !this.permissionRevoked && this.scopes.includes("studio:read");
  }

  private record(event: string, extra: Record<string, any> = {}): number {
    this.sequence += 1;
    this.timeline.push({ sequence: this.sequence, event, ...extra });
    return this.sequence;
  }

  private atIso(now: any): string | null {
    const normalized = normalizeNow(now);
    return normalized ? normalized.iso : null;
  }

  beginRequest(): Record<string, any> {
    this.requestCounter += 1;
    const requestId = `req-${String(this.requestCounter).padStart(3, "0")}`;
    const token = {
      requestId,
      generation: this.generation,
      contextFingerprint: contextFingerprint(this.context),
    };
    const sequence = this.record("REQUEST_OPENED", { requestId, generation: this.generation });
    return { ...token, issuedSequence: sequence };
  }

  switchContext(nextContext: any, options: { now?: any } = {}): Record<string, any> {
    const normalized = normalizeContext(nextContext);
    const oldFp = contextFingerprint(this.context);
    const newFp = contextFingerprint(normalized);
    if (oldFp === newFp) {
      return cloneJson(this.context);
    }
    const fromGeneration = this.generation;
    this.generation += 1;
    this.context = { ...normalized, generation: this.generation };
    if (Array.isArray(nextContext?.scopes)) {
      this.scopes = nextContext.scopes.filter((s: any) => typeof s === "string");
    }
    this.activeResult = null;
    this.activeStatus = this.canRead() ? "cleared" : "forbidden";
    const seq = this.record("CONTEXT_SWITCH", {
      fromGeneration,
      toGeneration: this.generation,
      fromFingerprint: oldFp,
      toFingerprint: newFp,
      cleared: true,
      at: this.atIso(options.now),
    });
    this.clearLog.push({
      sequence: seq,
      reason: "CONTEXT_SWITCH",
      cleared: ["snapshot", "totals", "details"],
      generation: this.generation,
      at: this.atIso(options.now),
    });
    return cloneJson(this.context);
  }

  revokeRead(options: { now?: any } = {}): void {
    this.permissionRevoked = true;
    this.scopes = [];
    this.activeResult = benignForbiddenView();
    this.activeStatus = "forbidden";
    const seq = this.record("PERMISSION_REVOKED", {
      cleared: true,
      at: this.atIso(options.now),
    });
    this.clearLog.push({
      sequence: seq,
      reason: "PERMISSION_REVOKED",
      cleared: ["snapshot", "totals", "details"],
      generation: this.generation,
      at: this.atIso(options.now),
    });
    this.accessRecords.push({
      sequence: seq,
      action: "REVOKE_READ",
      status: "forbidden",
      at: this.atIso(options.now),
    });
  }

  private rejectLate(token: Record<string, any>, now: any, code: string, message: string): Record<string, any> {
    const seq = this.record("LATE_RESULT_DROPPED", {
      requestId: token?.requestId ?? null,
      tokenGeneration: token?.generation ?? null,
      currentGeneration: this.generation,
      code,
      accepted: false,
      at: this.atIso(now),
    });
    this.accessRecords.push({
      sequence: seq,
      action: "OPEN_REPORT",
      status: "discarded",
      errorCode: code,
      requestId: token?.requestId ?? null,
      at: this.atIso(now),
    });
    return discardedResult(code, message, now, {
      contextGeneration: {
        checked: true, valid: false,
        expected: this.generation,
        received: token?.generation ?? null,
        identityMatch: token?.contextFingerprint === contextFingerprint(this.context),
        generationMatch: token?.generation === this.generation,
      },
    });
  }

  openReport(report: any, options: { token?: Record<string, any> | null; now?: any } = {}): Record<string, any> {
    const effectiveNow = options.now !== undefined ? options.now : this.defaultNow;
    const token = options.token ?? null;
    if (!this.canRead()) {
      const seq = this.record("RESULT_REJECTED", {
        requestId: token?.requestId ?? "open-forbidden",
        code: "NO_READ_PERMISSION",
        accepted: false,
        at: this.atIso(effectiveNow),
      });
      this.accessRecords.push({
        sequence: seq, action: "OPEN_REPORT", status: "forbidden",
        errorCode: "NO_READ_PERMISSION", at: this.atIso(effectiveNow),
      });
      this.activeResult = benignForbiddenView();
      this.activeStatus = "forbidden";
      return cloneJson(benignForbiddenView());
    }
    if (token && (token.generation !== this.generation
      || token.contextFingerprint !== contextFingerprint(this.context))) {
      return this.rejectLate(token, effectiveNow, "LATE_RESULT_STALE_CONTEXT",
        "迟到结果属于旧上下文代次，已丢弃且不覆盖当前目标");
    }

    const adapted = adaptReport(report, { context: this.context, now: effectiveNow });
    if (adapted.status === "discarded") {
      const seq = this.record("LATE_RESULT_DROPPED", {
        requestId: token?.requestId ?? null,
        code: adapted.errorCode,
        accepted: false,
        at: this.atIso(effectiveNow),
      });
      this.accessRecords.push({
        sequence: seq, action: "OPEN_REPORT", status: "discarded",
        errorCode: adapted.errorCode, requestId: token?.requestId ?? null, at: this.atIso(effectiveNow),
      });
      return adapted;
    }
    if (adapted.status === "empty") {
      this.activeResult = adapted;
      this.activeStatus = "empty";
      const seq = this.record("EMPTY_OPENED", {
        requestId: token?.requestId ?? null, status: "empty", accepted: true, at: this.atIso(effectiveNow),
      });
      this.accessRecords.push({
        sequence: seq, action: "OPEN_REPORT", status: "empty", at: this.atIso(effectiveNow),
      });
      return adapted;
    }
    if (adapted.status === "invalid_format" || adapted.status === "unsupported_version") {
      this.activeResult = adapted;
      this.activeStatus = adapted.status;
      const seq = this.record("FORMAT_REJECTED", {
        requestId: token?.requestId ?? null, status: adapted.status,
        errorCode: adapted.errorCode, accepted: false, at: this.atIso(effectiveNow),
      });
      this.accessRecords.push({
        sequence: seq, action: "OPEN_REPORT", status: adapted.status,
        errorCode: adapted.errorCode, at: this.atIso(effectiveNow),
      });
      return adapted;
    }

    const reference = adapted.reportMeta?.reportRef || adapted.reportMeta?.reportId || null;
    if (reference && this.referenceIndex.has(reference)) {
      const previous = this.referenceIndex.get(reference);
      if (previous.fingerprint !== adapted.reportMeta.contentFingerprint) {
        const seq = this.record("CONFLICT_QUARANTINED", {
          requestId: token?.requestId ?? null,
          reference,
          reason: "SAME_REFERENCE_DIFFERENT_CONTENT",
          accepted: false,
          at: adapted.freshness.evaluatedAt,
        });
        const conflict = {
          reference,
          reason: "SAME_REFERENCE_DIFFERENT_CONTENT",
          existingFingerprint: previous.fingerprint,
          incomingFingerprint: adapted.reportMeta.contentFingerprint,
          at: adapted.freshness.evaluatedAt,
          sequence: seq,
        };
        this.conflictQueue.push(conflict);
        this.accessRecords.push({
          sequence: seq, action: "OPEN_REPORT", status: "conflict",
          errorCode: "SAME_REFERENCE_CONFLICT", reportRef: reference,
          at: adapted.freshness.evaluatedAt,
        });
        return cloneJson(conflictResult(adapted, conflict));
      }
    } else if (reference) {
      this.referenceIndex.set(reference, {
        fingerprint: adapted.reportMeta.contentFingerprint,
        acceptedAt: adapted.freshness.evaluatedAt,
      });
    }

    this.activeResult = cloneJson(adapted);
    this.activeStatus = adapted.status;
    const seq = this.record("RESULT_ACCEPTED", {
      requestId: token?.requestId ?? null,
      status: adapted.status,
      freshness: adapted.freshness.state,
      generation: this.generation,
      accepted: true,
      at: adapted.freshness.evaluatedAt,
    });
    this.accessRecords.push({
      sequence: seq, action: "OPEN_REPORT", status: adapted.status,
      freshness: adapted.freshness.state, reportRef: reference,
      at: adapted.freshness.evaluatedAt,
    });
    return cloneJson(adapted);
  }

  getState(): Record<string, any> {
    let view: Record<string, any>;
    if (this.activeResult) {
      view = {
        status: this.activeResult.status,
        errorCode: this.activeResult.errorCode ?? null,
        guidance: this.activeResult.guidance ?? null,
        snapshot: this.activeResult.snapshot ?? null,
        totals: this.activeResult.totals ?? null,
        freshness: this.activeResult.freshness ?? null,
        format: this.activeResult.format ?? null,
        actions: [],
        readOnly: true,
        writable: false,
        page: { ...PAGE },
      };
    } else if (!this.canRead()) {
      view = benignForbiddenView();
    } else {
      view = {
        status: this.activeStatus,
        errorCode: this.activeStatus === "cleared" ? "CONTEXT_SWITCHED_CLEARED" : null,
        guidance: this.activeStatus === "cleared" ? "上下文已切换，旧正文已清空" : "尚未打开获准快照",
        snapshot: null,
        totals: null,
        freshness: null,
        format: null,
        actions: [],
        readOnly: true,
        writable: false,
        page: { ...PAGE },
      };
    }
    return cloneJson({
      kind: "StudioReportSessionState",
      task: "W05",
      context: this.context,
      generation: this.generation,
      permission: {
        canRead: this.canRead(),
        scopes: [...this.scopes],
        revoked: this.permissionRevoked,
      },
      service: {
        closed: !this.serviceAvailable,
        offline: this.offline,
        onlineRequests: 0,
        snapshotReadable: true,
      },
      view,
      page: { ...PAGE },
      timeline: this.timeline,
      accessRecords: this.accessRecords,
      clearLog: this.clearLog,
      conflictQueue: this.conflictQueue,
      boundary: {
        testedBoundary: BOUNDARY,
        claimsLiveUiVerified: false,
        note: "本地契约夹具；未验证现场 UI、实时服务或真实集群",
      },
    });
  }
}

export function createReportSession(options: { context?: any; now?: any; offline?: boolean; serviceAvailable?: boolean } = {}): ReportSession {
  return new ReportSession(options);
}
