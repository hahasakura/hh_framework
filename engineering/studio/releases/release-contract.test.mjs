// X05 发布面板契约测试：授权测试空间发布一致性、只读拦截、摘要漂移/过期/观测未知阻止扩批、重试查原回执。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { blockExpandBatch, evaluateRelease, executeRelease, redact } from "./releaseModel.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const tsx = fs.readFileSync(path.join(here, "ReleasePage.tsx"), "utf8");
const css = fs.readFileSync(path.join(here, "releases.css"), "utf8");
const now = Date.parse("2027-01-02T10:00:00Z");
const plan = { version: "v1.2.3", planDigest: "sha256:plan1", targetDigest: "sha256:target1" };
const actor = { id: "u-release", roles: ["release-operator"], tenants: ["test-space"] };
const context = {
  testTenant: "test-space", expectedPlanDigest: "sha256:plan1", expectedTargetDigest: "sha256:target1",
  authorizationExpiresAt: "2027-01-02T12:00:00Z", observed: { status: "known", runningVersion: "v1.2.3" },
  idempotencyKey: "rel-1",
};
function fakeCli() {
  const calls = []; const receipts = new Map();
  return {
    calls, receipts,
    apply(req) { calls.push(req); const receipt = { key: req.idempotencyKey, version: req.version, runningVersion: req.version }; receipts.set(req.idempotencyKey, receipt); return receipt; },
    queryReceipt(key) { return receipts.get(key) || null; },
    observeVersion(key) { return receipts.get(key)?.version ?? null; },
  };
}
const cases = [];
function test(name, fn) { try { fn(); cases.push([name, true]); } catch (e) { cases.push([name, false]); console.error(`CASE ${name} failed: ${e.message}`); } }

test("TEST-095-AC01 authorized-release-ui-cli-running-version-consistent", () => {
  const cli = fakeCli();
  const result = executeRelease(plan, actor, context, cli, now);
  assert.equal(result.executed, true);
  assert.equal(result.code, "RELEASED");
  assert.equal(result.uiVersion, "v1.2.3");
  assert.equal(result.cliVersion, "v1.2.3");
  assert.equal(result.runningVersion, "v1.2.3");
  assert.equal(result.adminChannelUsed, false);
  assert.equal(cli.calls.length, 1);
  assert.equal(cli.calls[0].idempotencyKey, "rel-1");
});
test("TEST-095-AC02 no-auth-or-plan-drift-cannot-execute", () => {
  const cli = fakeCli();
  const noAuth = executeRelease(plan, { id: "u-view", roles: ["viewer"], tenants: ["test-space"] }, context, cli, now);
  assert.equal(noAuth.executed, false);
  assert.equal(noAuth.code, "NO_RELEASE_IDENTITY");
  const drifted = executeRelease(plan, actor, { ...context, expectedPlanDigest: "sha256:other" }, cli, now);
  assert.equal(drifted.executed, false);
  assert.equal(drifted.code, "PLAN_DIGEST_MISMATCH");
  assert.equal(cli.calls.length, 0);
  const wrongSpace = executeRelease(plan, { ...actor, tenants: ["prod"] }, context, cli, now);
  assert.equal(wrongSpace.executed, false);
  assert.equal(wrongSpace.code, "TEST_SPACE_NOT_AUTHORIZED");
  assert.equal(cli.calls.length, 0);
  const admin = evaluateRelease({ ...plan, clusterAdmin: true }, actor, context, now);
  assert.equal(admin.allowed, false);
  assert.ok(admin.reasons.includes("CLUSTER_ADMIN_FORBIDDEN"));
});
test("TEST-095-AC02 no-cluster-admin-channel-in-ui", () => {
  assert.equal(/kubeconfig|cluster-admin|kubectl/i.test(tsx), false);
  assert.equal(/fetch\(|XMLHttpRequest|WebSocket/i.test(tsx), false);
  assert.ok(tsx.includes("获准 CLI"));
  const red = redact({ kubeconfig: "raw", token: "x", ok: "value" });
  assert.equal(red.kubeconfig, "[REDACTED]");
  assert.equal(red.token, "[REDACTED]");
  assert.equal(red.ok, "value");
});
test("TEST-095-AC03 summary-change-expired-auth-unknown-observation-block-expansion", () => {
  const batch = { planDigest: "sha256:plan1", targetDigest: "sha256:target1", items: ["node-a", "node-b"] };
  assert.equal(blockExpandBatch(context, batch, now).expanded, true);
  const planChanged = blockExpandBatch(context, { ...batch, planDigest: "sha256:plan2" }, now);
  assert.equal(planChanged.expanded, false);
  assert.ok(planChanged.reasons.includes("PLAN_DIGEST_CHANGED"));
  const targetChanged = blockExpandBatch(context, { ...batch, targetDigest: "sha256:target2" }, now);
  assert.equal(targetChanged.expanded, false);
  assert.ok(targetChanged.reasons.includes("TARGET_DIGEST_CHANGED"));
  const expired = blockExpandBatch({ ...context, authorizationExpiresAt: "2027-01-01T00:00:00Z" }, batch, now);
  assert.equal(expired.expanded, false);
  assert.ok(expired.reasons.includes("AUTHORIZATION_EXPIRED"));
  const unknown = blockExpandBatch({ ...context, observed: { status: "unknown" } }, batch, now);
  assert.equal(unknown.expanded, false);
  assert.ok(unknown.reasons.includes("OBSERVATION_UNKNOWN"));
});
test("TEST-095-AC03 retry-queries-original-receipt-and-ui-has-no-admin-permission", () => {
  const cli = fakeCli();
  const first = executeRelease(plan, actor, context, cli, now);
  assert.equal(first.executed, true);
  const retry = executeRelease(plan, actor, { ...context, lastReceiptKey: "rel-1" }, cli, now);
  assert.equal(retry.executed, false);
  assert.equal(retry.code, "RETRY_QUERY_EXISTING_RECEIPT");
  assert.equal(retry.receipt.version, "v1.2.3");
  assert.equal(cli.calls.length, 1, "重试不得重复调用发布");
  assert.ok(tsx.includes("aria-disabled"));
  assert.ok(css.includes("overflow-wrap: anywhere") && css.includes("@media"));
});
for (const [name, ok] of cases) console.log(`CASE ${name} ${ok ? "passed" : "failed"}`);
process.exit(cases.every(([, ok]) => ok) ? 0 : 1);
