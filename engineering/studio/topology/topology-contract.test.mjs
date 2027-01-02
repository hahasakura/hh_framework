// X03 拓扑契约测试：实际执行视图模型函数并核对只读页面静态边界。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildTopology, normalizeStatus, redact, safeFilterParam, STATUS_LABELS } from "./topologyModel.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const tsx = fs.readFileSync(path.join(here, "TopologyPage.tsx"), "utf8");
const css = fs.readFileSync(path.join(here, "topology.css"), "utf8");
const now = Date.parse("2027-01-02T10:00:00Z");
const modules = Array.from({ length: 8 }, (_, i) => ({ id: `M${i + 1}`, name: `模块${i + 1}`, lastVerifiedAt: "2027-01-02T09:50:00Z", instances: [] }));
const snapshot = {
  lastVerifiedAt: "2027-01-02T09:50:00Z",
  applications: [{ id: "sandbox", name: "沙箱" }, { id: "iam", name: "身份" }],
  modules,
  components: [
    { id: "gateway", name: "实时网关", installed: true, lastVerifiedAt: "2027-01-02T09:50:00Z" },
    { id: "worker", name: "任务执行", installed: true, lastVerifiedAt: "2027-01-02T09:50:00Z", drifted: true },
    { id: "phantom", name: "未安装组件", installed: false },
  ],
  instances: [
    { id: "gw-1", componentId: "gateway", workload: "hh-server", node: "node-a", imageDigest: "sha256:aaa" },
    { id: "gw-2", componentId: "gateway", workload: "hh-server", node: "node-b", imageDigest: "sha256:aaa" },
    { id: "wk-1", componentId: "worker", workload: "hh-worker", node: "node-a", imageDigest: "sha256:bbb" },
  ],
};
const app = { id: "sandbox", name: "沙箱", enabledModules: modules.map((m) => m.id), dependencies: [{ componentId: "gateway", name: "hh-server" }, { componentId: "worker", name: "hh-worker" }, { componentId: "phantom", name: "ghost" }] };
snapshot.applications[0] = app;

const cases = [];
function test(name, fn) {
  try { fn(); cases.push([name, true]); }
  catch (error) { cases.push([name, false]); console.error(`CASE ${name} failed: ${error.message}`); }
}

test("TEST-093-AC01 filter-app-traces-actual-instances-and-images", () => {
  const model = buildTopology(snapshot, "sandbox", now);
  assert.equal(model.selectedApp.id, "sandbox");
  assert.equal(model.workloads.filter((w) => w.installed).length, 2);
  assert.equal(model.instances.length, 3);
  assert.equal(model.workloads.find((w) => w.name === "hh-server").image, "sha256:aaa");
  assert.deepEqual(model.instances.map((i) => i.imageDigest).sort(), ["sha256:aaa", "sha256:aaa", "sha256:bbb"]);
  assert.equal(model.writable, false);
  assert.deepEqual(model.actions, []);
});
test("TEST-093-AC01 uninstalled-component-not-fabricated", () => {
  const model = buildTopology(snapshot, "sandbox", now);
  const ghost = model.workloads.find((w) => w.componentId === "phantom");
  assert.equal(ghost.installed, false);
  assert.equal(ghost.nodes.length, 0);
  assert.equal(ghost.image, null);
  assert.equal(ghost.status, "unknown");
  assert.equal(model.instances.some((i) => i.workload === "ghost"), false);
});
test("TEST-093-AC02 stale-unreadable-not-ready-distinguished", () => {
  assert.equal(normalizeStatus({ stale: true, instances: [{}] }, now), "stale");
  assert.equal(normalizeStatus({ unreadable: true, instances: [{}] }, now), "unreadable");
  assert.equal(normalizeStatus({ ready: false, instances: [{}] }, now), "not_ready");
  assert.equal(normalizeStatus({ lastVerifiedAt: "2026-12-01T00:00:00Z", ttlSeconds: 60, instances: [{}] }, now), "stale");
  assert.notEqual(STATUS_LABELS.stale, STATUS_LABELS.unreadable);
  assert.notEqual(STATUS_LABELS.unreadable, STATUS_LABELS.not_ready);
});
test("TEST-093-AC02 unknown-not-marked-normal", () => {
  assert.equal(normalizeStatus({ instances: [] }, now), "unknown");
  assert.equal(normalizeStatus({ instances: [{}], actualDigest: null }, now), "unknown");
  const model = buildTopology({ ...snapshot, applications: [{ ...app, dependencies: [{ componentId: "phantom", name: "ghost" }] }] }, "sandbox", now);
  assert.equal(model.workloads[0].status, "unknown");
  assert.notEqual(model.workloads[0].status, "normal");
});
test("TEST-093-AC03 eight-modules-not-eight-workloads", () => {
  const model = buildTopology(snapshot, "sandbox", now);
  assert.equal(model.modules.length, 8);
  assert.equal(model.modules.filter((m) => m.kind === "logical-module").length, 8);
  assert.equal(model.workloads.filter((w) => w.installed).length, 2);
  assert.notEqual(model.modules.length, model.workloads.filter((w) => w.installed).length);
});
test("TEST-093-AC03 read-only-no-credentials-no-write-entry", () => {
  const unsafe = { applications: [{ id: "a", name: "A", dependencies: [] }], components: [], modules: [], kubeconfig: "raw", password: "p", note: "token=abc", instances: [{ token: "secret" }] };
  const red = redact(unsafe);
  assert.equal(red.kubeconfig, "[REDACTED]");
  assert.equal(red.password, "[REDACTED]");
  assert.equal(red.note, "[REDACTED]");
  assert.equal(red.instances[0].token, "[REDACTED]");
  assert.equal(safeFilterParam("sandbox"), "sandbox");
  assert.equal(safeFilterParam("../secret"), null);
  assert.equal(safeFilterParam("token=abc"), null);
  // 页面不包含写入按钮或执行入口，只有只读筛选
  assert.equal(/<button|onClick=\{[^}]*?(create|delete|update|apply|exec|scale)/i.test(tsx), false);
  assert.equal(/create|delete|update|patch|scale/i.test(tsx.replace(/onFilterChange/g, "")), false);
  assert.ok(tsx.includes("read-only") || tsx.includes("只读"));
  assert.ok(css.includes("overflow-wrap: anywhere"));
  assert.ok(css.includes("@media"));
});
for (const [name, passed] of cases) console.log(`CASE ${name} ${passed ? "passed" : "failed"}`);
process.exit(cases.every(([, ok]) => ok) ? 0 : 1);
