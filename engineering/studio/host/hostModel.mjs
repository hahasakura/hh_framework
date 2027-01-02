// W03 工作台宿主视图模型：HH 工程壳装配、扩展注册、授权代次、离线回放宿主与授权门控。
// 仅处理合成/脱敏离线资料；不连接集群、不发起在线执行、不写业务表、不缓存敏感凭据。
// 在线读取只走同源 BFF；本模型只决定宿主可见状态与展示判定，不在组件内推断发布结论。

const SECRET_KEY = /(password|passwd|pwd|token|secret|credential|private[_-]?key|kubeconfig|authorization|api[_-]?key)/i;
const SECRET_VALUE = /(-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:password|passwd|pwd|token|secret|api[_-]?key)\s*[:=]\s*\S+|sk-[A-Za-z0-9]{8,}|Bearer\s+[A-Za-z0-9._\-]{12,})/gi;
// 文本安全边界：React 仅作文本节点渲染，不使用 HTML 注入渲染，也不依赖正则剥离 HTML。

export const HOST_KIND = "hh-studio-host";
export const HOST_VERSION = "1.0";
export const BOUNDARY = "local-contract-fixture";
// 已登记可由宿主装配的路由标识；未登记入口不得由宿主自行注册
const REGISTERED_ROUTE_IDS = Object.freeze(["topology"]);
const EXTENSION_KINDS = Object.freeze(["route", "panel", "adapter"]);

/** 宿主契约错误：只携带错误码与位置，不携带原始敏感值。 */
export class HostError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

/** 递归脱敏：敏感键对应值与敏感值文本一律替换为占位符。 */
export function redact(value) {
  if (Array.isArray(value)) return value.map(redact);
  if (value && typeof value === "object") {
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      out[k] = SECRET_KEY.test(k) ? "[REDACTED]" : redact(v);
    }
    return out;
  }
  if (typeof value === "string") return SECRET_VALUE.test(value) ? "[REDACTED]" : value;
  return value;
}

/** 判定文本中是否仍含可识别敏感值（用于断言不外泄）。 */
export function containsSecret(raw) {
  return typeof raw === "string" && SECRET_VALUE.test(raw);
}

/**
 * 安全呈现文本：剥离脚本/事件处理器/协议跳转，敏感值脱敏。
 * 返回纯展示文本；React 层只作为文本节点渲染，不执行其中任何标记。
 */
export function sanitizeText(raw) {
  if (raw === null || raw === undefined) return "";
  const text = String(raw);
  if (containsSecret(text)) return "[REDACTED]";
  // 纯文本渲染边界：转义 HTML 元字符并替换事件/协议分隔符，避免 HTML/脚本注入
  const escaped = text
    .split("&").join("&amp;")
    .split("<").join("&lt;")
    .split(">").join("&gt;")
    .split("=").join("&#61;")
    .split(":").join("&#58;");
  return escaped.trim();
}

/** 授权代次是否有效：授权对象存在、代次为正整数且含只读范围。 */
export function isAuthorized(authorization) {
  if (!authorization || typeof authorization !== "object") return false;
  const generation = Number(authorization.generation);
  const scopes = Array.isArray(authorization.scopes) ? authorization.scopes : [];
  return Number.isInteger(generation) && generation >= 1
    && typeof authorization.subject === "string" && authorization.subject.length > 0
    && scopes.includes("studio:read");
}

/**
 * 注册扩展（纯函数）：返回新的扩展数组；拒绝重复标识与非法类型。
 * 扩展只登记归属与入口，不携带执行动作或凭据。
 */
export function registerExtension(extensions, extension) {
  if (!extension || typeof extension !== "object") {
    throw new HostError("INVALID_EXTENSION", "扩展必须为对象");
  }
  const id = String(extension.id ?? "").trim();
  const name = String(extension.name ?? "").trim();
  const kind = extension.kind;
  if (!id || !name) throw new HostError("INVALID_EXTENSION", "扩展缺少 id 或 name");
  if (!EXTENSION_KINDS.includes(kind)) throw new HostError("INVALID_EXTENSION", "扩展类型未登记");
  const existing = Array.isArray(extensions) ? extensions : [];
  if (existing.some((item) => item.id === id)) {
    throw new HostError("DUPLICATE_EXTENSION", `扩展标识重复: ${id}`);
  }
  return [...existing, { id, name, kind }];
}

function snapshotProjection(snapshot) {
  if (!snapshot || typeof snapshot !== "object") return null;
  const schemaVersion = snapshot.schemaVersion || snapshot.schema_version;
  const capturedAt = snapshot.capturedAt ?? snapshot.captured_at;
  if (!schemaVersion || !capturedAt) {
    throw new HostError("INVALID_SNAPSHOT", "离线快照缺少 schemaVersion 或 capturedAt");
  }
  return redact(snapshot);
}

/**
 * 装配独立 HH 工程壳。
 * @param {object} options
 * @param {object|null} options.authorization 授权代次对象
 * @param {boolean} options.offline 是否离线回放模式
 * @param {Array} options.extensions 已登记扩展
 * @param {object|null} options.snapshot 获准离线快照投影输入
 * @param {string[]} options.routeIds 已登记路由标识
 * @returns {object} 宿主视图状态：独立启动入口、扩展、授权代次、离线回放宿主、门控正文与只读动作清单
 */
export function assembleShell(options = {}) {
  const { authorization = null, offline = true, extensions = [], snapshot = null,
    routeIds = [...REGISTERED_ROUTE_IDS] } = options;
  const authorized = isAuthorized(authorization);

  // 离线时不得加载在线执行器；缺授权同样不加载。在线执行器在本层只登记描述符，不启动。
  const onlineExecutor = offline || !authorized
    ? null
    : { kind: "bff-online-executor", loaded: false, channel: "same-origin-bff" };

  let body = null;
  let bodyCleared = false;
  let guidance = "";
  if (!authorized) {
    // 缺授权：清空正文，只保留宿主引导，不回显项目或统计信息
    bodyCleared = true;
    guidance = "缺少授权：正文已清空，仅保留宿主引导与离线快照入口";
  } else {
    body = snapshotProjection(snapshot);
    guidance = offline ? "离线回放：仅展示获准脱敏快照，不发起检查或交接" : "在线读取：经同源 BFF 获取最小数据集";
  }

  const registeredExtensions = Array.isArray(extensions) && extensions.length
    ? extensions.reduce((acc, ext) => registerExtension(acc, ext), [])
    : [];

  return {
    entry: { kind: "independent-startup", host: HOST_KIND, version: HOST_VERSION },
    routes: [...routeIds],
    extensions: registeredExtensions,
    authorization: authorized
      ? { subject: authorization.subject, generation: authorization.generation, scopes: authorization.scopes }
      : null,
    offlineReplay: { mode: "offline-replay", bound: snapshot != null, readable: snapshot != null && authorized },
    onlineExecutor,
    body,
    bodyCleared,
    guidance,
    // 宿主只读：动作清单恒为空，无写入、执行、扩缩容或删除入口
    actions: [],
    boundary: BOUNDARY,
    claimsLiveUiVerified: false,
  };
}

/**
 * SV64 进入场景：无项目 / 无权限 / 仅有合法离线快照。
 * @param {object} options
 * @param {"no_project"|"forbidden"|"snapshot"} options.scenario
 * @param {object|null} options.snapshot 离线快照
 * @param {object|null} options.authorization 授权代次
 */
export function enterWorkspace({ scenario, snapshot = null, authorization = null } = {}) {
  if (!["no_project", "forbidden", "snapshot"].includes(scenario)) {
    throw new HostError("INVALID_SCENARIO", "进入场景未登记");
  }
  if (scenario === "no_project") {
    return {
      state: "empty",
      guidance: "暂无获准工作区：请从获准清单或脱敏快照进入",
      projectName: null,
      stats: null,
      snapshot: null,
      actions: [],
    };
  }
  if (scenario === "forbidden") {
    // 无权：不暴露名称、统计或任何执行动作
    return {
      state: "forbidden",
      guidance: "无权访问：不展示项目名称、统计或执行入口",
      projectName: null,
      stats: null,
      snapshot: null,
      actions: [],
    };
  }
  if (!isAuthorized(authorization)) {
    return {
      state: "forbidden",
      guidance: "授权缺失或已过期：快照不予读取",
      projectName: null,
      stats: null,
      snapshot: null,
      actions: [],
    };
  }
  let projection;
  try {
    projection = snapshotProjection(snapshot);
  } catch (error) {
    return { state: "invalid_format", guidance: error.message, snapshot: null, actions: [] };
  }
  return {
    state: "snapshot",
    guidance: "离线快照可读：只读展示，零越权统计与执行动作",
    projectName: projection.applications?.[0]?.name ?? null,
    stats: { applications: Array.isArray(projection.applications) ? projection.applications.length : 0 },
    snapshot: projection,
    readOnly: true,
    actions: [],
  };
}

/** 宿主是否含任何写入/执行动作（恒为 false，供页面与断言复用）。 */
export function hasWritableAction(shell) {
  return Array.isArray(shell?.actions) && shell.actions.length > 0;
}
