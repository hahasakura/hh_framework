// X04 证书引用契约测试：验证到期/未生效/域名不符状态、私钥脱敏、跨环境与误绑拒绝、失败保留旧引用。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { canViewCertificate, certificateState, coversDomains, exportRedacted, previewReplacement, redact } from "./certificatesModel.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const tsx = fs.readFileSync(path.join(here, "CertificatePage.tsx"), "utf8");
const css = fs.readFileSync(path.join(here, "certificates.css"), "utf8");
const now = Date.parse("2027-01-02T10:00:00Z");
const domain = ["api.example.test", "www.example.test"];
const base = { reference: "secret/dev/test-cert", env: "dev", version: "v1", tenantId: "T1", authorizedRoles: ["viewer"], domains: domain, notBefore: "2027-01-01T00:00:00Z", notAfter: "2027-03-01T00:00:00Z", targets: [{ name: "入口A", host: "api.example.test" }] };
const cases = [];
function test(name, fn) { try { fn(); cases.push([name, true]); } catch (e) { cases.push([name, false]); console.error(`CASE ${name} failed: ${e.message}`); } }

test("TEST-094-AC01 expired-notyet-valid-domain-mismatch-with-affected-targets", () => {
  const expired = certificateState({ ...base, notAfter: "2027-01-01T00:00:00Z" }, domain, now);
  assert.equal(expired.status, "expired");
  assert.deepEqual(expired.affectedTargets, domain);
  const notYet = certificateState({ ...base, notBefore: "2027-02-01T00:00:00Z" }, domain, now);
  assert.equal(notYet.status, "not_yet_valid");
  const mismatch = certificateState(base, ["api.example.test", "other.example.test"], now);
  assert.equal(mismatch.status, "domain_mismatch");
  assert.deepEqual(mismatch.affectedTargets, ["other.example.test"]);
  assert.equal(certificateState(base, domain, now).status, "valid");
  assert.equal(coversDomains({ domains: ["*.example.test"] }, ["a.example.test"]), true);
  assert.equal(coversDomains({ domains: ["*.example.test"] }, ["a.b.example.test"]), false);
});
test("TEST-094-AC02 ui-logs-export-never-show-private-key", () => {
  const cert = { ...base, privateKey: "-----BEGIN PRIVATE KEY-----\nSECRET", token: "tok", logs: ["key=-----BEGIN PRIVATE KEY-----"] };
  const exported = exportRedacted(cert, cert.logs);
  assert.equal(exported.certificate.privateKey, undefined);
  assert.equal(exported.certificate.token, "[REDACTED]");
  assert.equal(JSON.stringify(exported).includes("BEGIN PRIVATE KEY"), false);
  assert.equal(JSON.stringify(redact(cert)).includes("BEGIN PRIVATE KEY"), false);
  // 页面不渲染私钥字段、不调用真实 DNS 或公网证书接口
  assert.equal(/privateKey|BEGIN PRIVATE KEY/.test(tsx), false);
  assert.equal(/fetch\(|XMLHttpRequest|dns\.|acme\./i.test(tsx), false);
  assert.ok(css.includes("overflow-wrap: anywhere") && css.includes("@media"));
});
test("TEST-094-AC03 cross-env-misbind-and-private-key-read-rejected", () => {
  const cross = previewReplacement(base, { ...base, reference: "secret/prod/test-cert", env: "prod", version: "v2" }, { domains: domain, targetEnv: "dev", nowMs: now });
  assert.equal(cross.accepted, false);
  assert.equal(cross.code, "CROSS_ENV_REFERENCE");
  assert.equal(cross.keptReference.reference, base.reference);
  const misbind = previewReplacement(base, { ...base, reference: "secret/dev/test-cert-v2", version: "v2", domains: ["api.example.test"] }, { domains: domain, targetEnv: "dev", nowMs: now });
  assert.equal(misbind.accepted, false);
  assert.equal(misbind.code, "DOMAIN_MISMATCH");
  assert.equal(misbind.keptReference.reference, base.reference);
  const rogue = previewReplacement(base, { ...base, reference: "secret/dev/rogue", version: "v2", privateKey: "-----BEGIN PRIVATE KEY-----" }, { domains: domain, targetEnv: "dev", nowMs: now });
  assert.equal(rogue.accepted, false);
  assert.equal(rogue.code, "PRIVATE_KEY_FORBIDDEN");
  assert.equal(rogue.keptReference.reference, base.reference);
  assert.equal(canViewCertificate({ tenants: ["T2"], roles: ["viewer"] }, base), false);
  assert.equal(canViewCertificate({ tenants: ["T1"], roles: ["viewer"] }, base), true);
});
test("TEST-094-AC03 failed-verification-keeps-previous-valid-reference", () => {
  const ok = previewReplacement(base, { ...base, reference: "secret/dev/test-cert-v2", version: "v2" }, { domains: domain, targetEnv: "dev", nowMs: now });
  assert.equal(ok.accepted, true);
  assert.equal(ok.nextReference.reference, "secret/dev/test-cert-v2");
  assert.equal(ok.keptReference.reference, base.reference);
  assert.equal(ok.dnsChanged, false);
  const expiredCandidate = previewReplacement(base, { ...base, reference: "secret/dev/test-cert-old", version: "v3", notAfter: "2027-01-01T00:00:00Z" }, { domains: domain, targetEnv: "dev", nowMs: now });
  assert.equal(expiredCandidate.accepted, false);
  assert.equal(expiredCandidate.keptReference.reference, base.reference);
  assert.equal(expiredCandidate.keptReference.version, "v1");
});
for (const [name, ok] of cases) console.log(`CASE ${name} ${ok ? "passed" : "failed"}`);
process.exit(cases.every(([, ok]) => ok) ? 0 : 1);
