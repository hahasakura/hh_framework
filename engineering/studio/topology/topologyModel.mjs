// X03 Studio 只读拓扑视图模型：仅消费脱敏 plan/verify 结果，不产生写入口或凭据原文。
const SECRET_KEY = /(password|passwd|token|secret|credential|private[_-]?key|kubeconfig)/i;
const SECRET_VALUE = /(-----BEGIN [A-Z ]*PRIVATE KEY-----|(password|token|secret|api[_-]?key)\s*[:=]\s*\S+|sk-[A-Za-z0-9]{8,})/i;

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

export function normalizeStatus(entry, nowMs) {
  if (!entry || entry.unreadable === true || entry.error) return "unreadable";
  if (entry.ready === false || entry.status === "not_ready") return "not_ready";
  if (entry.stale === true) return "stale";
  if (entry.drifted === true || (entry.expectedDigest && entry.actualDigest && entry.expectedDigest !== entry.actualDigest)) {
    return "drifted";
  }
  const verified = entry.lastVerifiedAt ? Date.parse(entry.lastVerifiedAt) : NaN;
  const ttl = Number.isFinite(entry.ttlSeconds) ? entry.ttlSeconds : 3600;
  if (Number.isFinite(verified) && Number.isFinite(nowMs) && nowMs - verified > ttl * 1000) return "stale";
  if (!Number.isFinite(verified)) return "unknown";
  if (!entry.actualDigest || !Array.isArray(entry.instances) || entry.instances.length === 0) return "unknown";
  return "normal";
}

export function buildTopology(snapshotInput, selectedAppId, nowMs = Date.now()) {
  const snapshot = redact(snapshotInput || {});
  const apps = Array.isArray(snapshot.applications) ? snapshot.applications : [];
  const selected = selectedAppId || apps[0]?.id || null;
  const app = apps.find((a) => a.id === selected) || null;
  if (!app) {
    return { selectedApp: null, applications: apps.map((a) => ({ id: a.id, name: a.name })),
      modules: [], workloads: [], instances: [], writable: false, actions: [], empty: "unknown" };
  }
  // 逻辑模块按 plan 的八个模块归组，绝不把逻辑模块当成工作负载
  const moduleList = (Array.isArray(snapshot.modules) ? snapshot.modules : []).filter(
    (m) => !Array.isArray(app.enabledModules) || app.enabledModules.includes(m.id));
  const modules = moduleList.map((m) => ({
    id: String(m.id), name: String(m.name || m.id), kind: "logical-module",
    status: normalizeStatus({ ...m, instances: m.instances ?? (m.enabled === false ? [] : m.instances) }, nowMs),
    componentInstalled: m.installed !== false,
  }));
  const componentById = new Map((Array.isArray(snapshot.components) ? snapshot.components : []).map((c) => [c.id, c]));
  const workloads = [];
  const instances = [];
  for (const dep of Array.isArray(app.dependencies) ? app.dependencies : []) {
    const comp = componentById.get(dep.componentId);
    // 未安装组件不虚构节点，仅显示未知/未安装占位
    if (!comp || comp.installed === false) {
      workloads.push({
        id: `workload:${dep.componentId}`, name: dep.name || dep.componentId, componentId: dep.componentId,
        status: "unknown", installed: false, image: null, nodes: [],
      });
      continue;
    }
    const actualInstances = (Array.isArray(snapshot.instances) ? snapshot.instances : []).filter(
      (i) => i.componentId === dep.componentId && (!dep.name || i.workload === dep.name));
    const status = normalizeStatus({ ...comp, instances: actualInstances }, nowMs);
    const images = [...new Set(actualInstances.map((i) => i.imageDigest).filter(Boolean))];
    workloads.push({
      id: `workload:${dep.componentId}`, name: dep.name || comp.name || dep.componentId,
      componentId: dep.componentId, status, installed: true,
      image: images.length === 1 ? images[0] : images.length > 1 ? "drifted" : null,
      lastVerifiedAt: comp.lastVerifiedAt || null, configSummary: comp.configSummary || null,
      nodes: actualInstances.map((i) => i.node || "unknown"),
    });
    for (const inst of actualInstances) {
      instances.push({
        id: inst.id || `${dep.componentId}-${inst.node || "unknown"}`,
        workload: dep.name || comp.name || dep.componentId,
        imageDigest: inst.imageDigest || null, node: inst.node || "unknown",
        status: normalizeStatus({ ...comp, ...inst, instances: actualInstances }, nowMs),
      });
    }
  }
  return {
    selectedApp: { id: app.id, name: app.name || app.id },
    applications: apps.map((a) => ({ id: a.id, name: a.name || a.id })),
    modules, workloads, instances,
    lastVerifiedAt: snapshot.lastVerifiedAt || null,
    writable: false, actions: [], empty: workloads.length === 0 ? "no_dependencies" : null,
  };
}

export function safeFilterParam(raw) {
  // URL 只存非敏感应用筛选
  const value = String(raw ?? "").trim();
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(value)) return null;
  if (SECRET_VALUE.test(value)) return null;
  return value;
}

export const STATUS_LABELS = {
  normal: "正常", drifted: "漂移", stale: "过期", unreadable: "不可读",
  not_ready: "未就绪", unknown: "未知",
};
