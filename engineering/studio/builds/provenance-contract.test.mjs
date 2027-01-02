// W52 发行来源视图契约测试：实际执行视图模型函数并核对只读组件静态边界。
// 仅本地合成夹具；不连接集群、不触发临时构建或发布。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  evaluateCandidate,
  validCandidate,
  sameTagConflict,
  missingStaticArtifact,
  unverifiedOfflinePackage,
  incompleteSources,
  buildSuccessOnly,
  combinedUnavailable,
  CHAIN_KINDS,
} from "./provenanceModel.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const tsx = fs.readFileSync(path.join(here, "Provenance.tsx"), "utf8");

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

function byKind(view, kind) {
  return view.chain.find((entry) => entry.kind === kind);
}

// ---------- AC01：串联后端镜像、静态制品和发行锁，标注来源与兼容性 ----------
test("TEST-160-AC01 chains-image-static-artifact-release-lock", () => {
  const view = evaluateCandidate(validCandidate());
  assert.equal(view.selectable, true);
  assert.equal(view.chain.length, CHAIN_KINDS.length);
  for (const kind of ["backend_image", "static_artifact", "release_lock"]) {
    const entry = byKind(view, kind);
    assert.ok(entry, `缺少链节点 ${kind}`);
    assert.equal(entry.present, true, `${kind} 应已登记`);
    assert.ok(entry.source, `${kind} 必须标注来源`);
    assert.ok(entry.digest, `${kind} 必须标注摘要`);
  }
  // 发行锁必须同时回链镜像、静态制品与源码修订
  const lock = byKind(view, "release_lock");
  assert.ok(lock.linkedTo.includes("backend_image"));
  assert.ok(lock.linkedTo.includes("static_artifact"));
  assert.ok(lock.linkedTo.includes("source_revision"));
});

test("TEST-160-AC01 source-and-compatibility-annotated-per-entry", () => {
  const view = evaluateCandidate(validCandidate());
  for (const entry of view.chain) {
    assert.ok(entry.label, `${entry.kind} 缺少中文标签`);
    assert.ok(entry.source, `${entry.kind} 缺少来源标注`);
    assert.ok(/^[0-9a-f]{16,}$/.test(entry.digest), `${entry.kind} 摘要格式异常`);
    assert.ok(["verified", "locked", "unknown", "incompatible", "missing"].includes(entry.status));
  }
  assert.equal(view.compatibility.compatible, true);
  assert.ok(view.compatibility.runtime, "必须标注运行时兼容性");
  assert.ok(view.sourceRevision.ref && view.sourceRevision.digest, "源码修订必须有引用与摘要");
});

// ---------- AC02：同标签异摘要或缺少静态制品时不可选 ----------
test("TEST-160-AC02 same-tag-different-digest-not-selectable", () => {
  const view = evaluateCandidate(sameTagConflict());
  assert.equal(view.selectable, false);
  const codes = view.blockingIssues.map((i) => i.code);
  assert.ok(codes.includes("SAME_TAG_DIFFERENT_DIGEST"), `应识别同标签异摘要: ${codes}`);
  const conflict = view.blockingIssues.find((i) => i.code === "SAME_TAG_DIFFERENT_DIGEST");
  assert.equal(conflict.tag, "hh-server:v0.4.0");
  assert.ok(conflict.digests.length >= 2, "必须保留同标签下的多个摘要");
  assert.ok(byKind(view, "backend_image").status === "drift");
});

test("TEST-160-AC02 missing-static-artifact-not-selectable", () => {
  const view = evaluateCandidate(missingStaticArtifact());
  assert.equal(view.selectable, false);
  const codes = view.blockingIssues.map((i) => i.code);
  assert.ok(codes.includes("MISSING_ARTIFACT"), `应识别缺失静态制品: ${codes}`);
  assert.ok(view.missingItems.includes("static_artifact"), "缺失项必须指向静态制品");
  assert.equal(byKind(view, "static_artifact").present, false);
});

// ---------- AC03（SV68）：从源码版本核对工作区锁、镜像、静态入口、迁移及发行锁 ----------
test("TEST-160-AC03 each-item-has-source-and-digest", () => {
  const view = evaluateCandidate(validCandidate());
  for (const kind of ["workspace_lock", "backend_image", "static_artifact", "migration", "release_lock"]) {
    const entry = byKind(view, kind);
    assert.ok(entry, `SV68 缺少链节点 ${kind}`);
    assert.ok(entry.source, `${kind} 必须有来源`);
    assert.ok(entry.digest, `${kind} 必须有摘要`);
    assert.equal(entry.verified, true, `${kind} 必须经交付核验`);
  }
  assert.equal(byKind(view, "release_lock").status, "locked");
  assert.ok(byKind(view, "migration").present, "迁移脚本必须纳入来源核对");
  assert.equal(view.deliveryVerified, true, "逐项核验通过后才可标记交付已核验");
});

test("TEST-160-AC03 build-success-not-delivery-verification", () => {
  const view = evaluateCandidate(buildSuccessOnly());
  assert.equal(view.build.success, true, "夹具构造为构建成功");
  assert.equal(view.deliveryVerified, false, "构建成功不能替代交付核验");
  assert.equal(view.selectable, false, "未完成交付核验的候选不可选");
  assert.ok(/构建成功/.test(view.verificationNote), "必须保留构建成功不等于交付核验的说明");
  for (const entry of view.chain) {
    assert.notEqual(entry.status, "verified", "不得因构建成功把链节点标记为已核验");
  }
});

// ---------- AC04（SV69）：缺制品、同标签异摘要、未核实离线包 → 候选不可用，不触发构建/发布 ----------
test("TEST-160-AC04 missing-artifact-points-to-missing-item", () => {
  const view = evaluateCandidate(missingStaticArtifact());
  assert.equal(view.selectable, false);
  assert.ok(view.missingItems.length >= 1, "必须列出缺失项");
  const issue = view.blockingIssues.find((i) => i.code === "MISSING_ARTIFACT");
  assert.ok(issue.pointer, "拒绝结论必须指向缺失项");
  assert.equal(issue.pointer, "static_artifact");
  assert.deepEqual(view.actions, [], "缺制品时不得触发临时构建或发布动作");
  assert.equal(view.writable, false);
});

test("TEST-160-AC04 conflict-and-unverified-offline-package-enumerated", () => {
  const view = evaluateCandidate(combinedUnavailable());
  assert.equal(view.selectable, false);
  const codes = new Set(view.blockingIssues.map((i) => i.code));
  assert.ok(codes.has("SAME_TAG_DIFFERENT_DIGEST"));
  assert.ok(codes.has("OFFLINE_PACKAGE_UNVERIFIED"));
  assert.ok(codes.has("MISSING_ARTIFACT"));
  assert.ok(view.missingItems.includes("static_artifact"));
  const offline = byKind(view, "offline_package");
  assert.equal(offline.present, true);
  assert.equal(offline.verified, false);
  assert.deepEqual(view.actions, [], "不得为不可用候选登记临时构建/发布动作");
});

test("TEST-160-AC04 incomplete-source-or-digest-blocked", () => {
  const view = evaluateCandidate(incompleteSources());
  assert.equal(view.selectable, false);
  const codes = view.blockingIssues.map((i) => i.code);
  assert.ok(codes.some((c) => c === "MISSING_SOURCE" || c === "MISSING_DIGEST"));
  assert.ok(view.chain.some((e) => e.status === "unknown"));
});

test("TEST-160-AC04 read-only-component-no-build-release-entry", () => {
  assert.equal(/<button|onClick=\{[^}]*?(create|delete|update|apply|exec|scale|release|build)/i.test(tsx), false);
  assert.equal(/create|delete|update|patch|scale/i.test(tsx), false);
  assert.ok(tsx.includes("只读") || tsx.includes("read-only"));
  assert.ok(tsx.includes("来源") && tsx.includes("兼容"), "组件必须呈现来源与兼容性标注");
  const view = evaluateCandidate(unverifiedOfflinePackage());
  assert.equal(view.selectable, false);
  assert.ok(view.blockingIssues.some((i) => i.code === "OFFLINE_PACKAGE_UNVERIFIED"));
});

for (const [name, passed] of cases) console.log(`CASE ${name} ${passed ? "passed" : "failed"}`);
process.exit(cases.every(([, ok]) => ok) ? 0 : 1);
