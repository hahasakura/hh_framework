// W03 宿主契约测试：实际执行 hostModel.mjs 纯函数并核对 StudioShell.tsx 静态只读边界。
// 仅本地夹具：不连接集群、不发起在线执行、不读取凭据原文。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  assembleShell, enterWorkspace, registerExtension, sanitizeText, redact,
  containsSecret, hasWritableAction, HostError, BOUNDARY,
} from "./hostModel.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const tsx = fs.readFileSync(path.join(here, "StudioShell.tsx"), "utf8");

const auth = { subject: "studio-reader", generation: 3, scopes: ["studio:read"] };
const snapshot = {
  schemaVersion: "1.0",
  capturedAt: "2027-01-02T09:00:00Z",
  applications: [{ id: "sandbox", name: "沙箱工作区" }],
  note: "token=abcdefgh1234567890",
};

const cases = [];
function test(name, fn) {
  try {
    fn();
    cases.push([name, true]);
  } catch (error) {
    cases.push([name, false]);
    console.error(`CASE ${name} failed: ${error.message}`);
  }
}

// ---------- AC01：独立启动、扩展注册、授权代次与离线回放宿主 ----------
test("TEST-111-AC01 shell-independent-entry-extensions-and-generation", () => {
  const shell = assembleShell({
    authorization: auth, offline: false, snapshot,
    extensions: [{ id: "topology", name: "只读拓扑", kind: "route" }],
  });
  assert.equal(shell.entry.kind, "independent-startup");
  assert.equal(shell.entry.host, "hh-studio-host");
  assert.ok(shell.entry.version);
  assert.deepEqual(shell.routes, ["topology"]);
  assert.equal(shell.extensions.length, 1);
  assert.equal(shell.extensions[0].id, "topology");
  assert.equal(shell.authorization.generation, 3);
  assert.equal(shell.authorization.subject, "studio-reader");
  assert.equal(shell.offlineReplay.bound, true);
  assert.equal(shell.offlineReplay.readable, true);
  assert.equal(shell.boundary, BOUNDARY);
  assert.equal(shell.claimsLiveUiVerified, false);
});

test("TEST-111-AC01 duplicate-and-invalid-extension-rejected", () => {
  const base = [{ id: "topology", name: "只读拓扑", kind: "route" }];
  assert.throws(() => registerExtension(base, { id: "topology", name: "重复", kind: "panel" }),
    (e) => e instanceof HostError && e.code === "DUPLICATE_EXTENSION");
  assert.throws(() => registerExtension(base, { id: "x", name: "未知类型", kind: "executor" }),
    (e) => e instanceof HostError && e.code === "INVALID_EXTENSION");
  assert.throws(() => registerExtension(base, { id: "", name: "缺标识" }), HostError);
});

// ---------- AC02：缺授权清空正文；离线不加载在线执行器 ----------
test("TEST-111-AC02 unauthorized-body-cleared-online-executor-absent", () => {
  const shell = assembleShell({ authorization: null, offline: true, snapshot });
  assert.equal(shell.body, null);
  assert.equal(shell.bodyCleared, true);
  assert.ok(shell.guidance.includes("授权"));
  assert.equal(shell.onlineExecutor, null);
  assert.deepEqual(shell.actions, []);
  assert.equal(shell.authorization, null);
});

test("TEST-111-AC02 offline-mode-does-not-load-online-executor", () => {
  const online = assembleShell({ authorization: auth, offline: true, snapshot });
  assert.equal(online.onlineExecutor, null);
  assert.equal(online.bodyCleared, false);
  const onlineOnly = assembleShell({ authorization: auth, offline: false, snapshot });
  assert.ok(onlineOnly.onlineExecutor);
  assert.equal(onlineOnly.onlineExecutor.loaded, false);
  assert.equal(onlineOnly.onlineExecutor.channel, "same-origin-bff");
});

// ---------- AC03：SV12 敏感标记与脚本文本安全呈现，无外泄、无访问写入 ----------
test("TEST-111-AC03 script-and-secret-text-safely-rendered", () => {
  const malicious = [
    "<script>alert('xss')</script>",
    "<img src=x onerror=alert(1)>",
    "javascript:fake-target",
    "password=Hunter2! token=sk-abcdefgh1234567890",
  ].join("\n");
  const safe = sanitizeText(malicious);
  assert.equal(/<script/i.test(safe), false);
  assert.equal(/on\w+\s*=/i.test(safe), false);
  assert.equal(/javascript:/i.test(safe), false);
  assert.equal(containsSecret(safe), false);
  assert.ok(!safe.includes("Hunter2"));
  assert.ok(!safe.includes("sk-abcdefgh"));
  const redacted = redact({ password: "p", nested: { token: "t" }, note: "ok" });
  assert.equal(redacted.password, "[REDACTED]");
  assert.equal(redacted.nested.token, "[REDACTED]");
  assert.equal(redacted.note, "ok");
});

test("TEST-111-AC03-no-target-access-or-write-action", () => {
  const shell = assembleShell({ authorization: auth, offline: true, snapshot });
  assert.deepEqual(shell.actions, []);
  assert.equal(hasWritableAction(shell), false);
  assert.equal(shell.onlineExecutor, null);
  // 页面静态边界：无写入/执行按钮，不使用 HTML 注入渲染
  assert.equal(/\b(create|delete|update|patch|scale|apply|exec|restart|rollback)\b/i.test(tsx), false);
  assert.equal(/dangerouslySetInnerHTML/i.test(tsx), false);
  assert.ok(tsx.includes("sanitizeText"));
});

// ---------- AC04：SV64 无项目 / 无权限 / 合法离线快照三态 ----------
test("TEST-111-AC04 no-project-entry-guidance-accurate", () => {
  const entry = enterWorkspace({ scenario: "no_project" });
  assert.equal(entry.state, "empty");
  assert.ok(entry.guidance.includes("工作区"));
  assert.equal(entry.snapshot, null);
  assert.equal(entry.stats, null);
  assert.deepEqual(entry.actions, []);
});

test("TEST-111-AC04 forbidden-leaks-no-name-or-stat", () => {
  const entry = enterWorkspace({ scenario: "forbidden", authorization: auth });
  assert.equal(entry.state, "forbidden");
  assert.equal(entry.projectName, null);
  assert.equal(entry.stats, null);
  assert.equal(entry.snapshot, null);
  assert.deepEqual(entry.actions, []);
  assert.ok(!entry.guidance.includes("沙箱"));
});

test("TEST-111-AC04 valid-snapshot-readable-read-only", () => {
  const entry = enterWorkspace({ scenario: "snapshot", snapshot, authorization: auth });
  assert.equal(entry.state, "snapshot");
  assert.equal(entry.readOnly, true);
  assert.equal(entry.readable ?? true, true);
  assert.equal(entry.snapshot.applications.length, 1);
  assert.equal(entry.stats.applications, 1);
  assert.deepEqual(entry.actions, []);
  assert.equal(hasWritableAction(entry), false);
  const bad = enterWorkspace({ scenario: "snapshot", snapshot: { schemaVersion: "1.0" }, authorization: auth });
  assert.equal(bad.state, "invalid_format");
});

for (const [name, passed] of cases) console.log(`CASE ${name} ${passed ? "passed" : "failed"}`);
process.exit(cases.every(([, ok]) => ok) ? 0 : 1);
