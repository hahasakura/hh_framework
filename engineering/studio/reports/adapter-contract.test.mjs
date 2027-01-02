// W05 报告适配与隔离契约夹具：验证字段白名单、脱敏、时效分区、上下文代次与冲突隔离。
// 仅使用合成离线样本，不连接集群、不启动服务、不读取凭据、不写业务表。
import * as adapter from "./adapter.ts";

const failures = [];
let caseCount = 0;

function test(group, name, fn) {
  caseCount += 1;
  try {
    const detail = fn() || "passed";
    console.log(`CASE|${group}|${name}|passed|${String(detail).replace(/\|/g, "/").replace(/\n/g, " ")}`);
  } catch (error) {
    const message = `${error?.name || "Error"}: ${error?.message || String(error)}`.slice(0, 600);
    failures.push(`${group}/${name}: ${message}`);
    console.log(`CASE|${group}|${name}|failed|${message.replace(/\|/g, "/").replace(/\n/g, " ")}`);
  }
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function makeContext(overrides = {}) {
  return {
    workspaceId: "ws-1",
    appId: "app-1",
    env: "test",
    clusterUid: "cluster-uid-a",
    namespace: "ns-a",
    subject: "user-1",
    authorizedPartition: "part-1",
    generation: 1,
    scopes: ["studio:read"],
    ...overrides,
  };
}

function makeReport(overrides = {}) {
  return {
    schemaVersion: "1.0",
    reportId: "rpt-1",
    reportRef: "ref-1",
    capturedAt: "2026-12-31T00:00:00Z",
    expiresAt: "2026-12-31T01:00:00Z",
    context: {
      workspaceId: "ws-1",
      appId: "app-1",
      env: "test",
      clusterUid: "cluster-uid-a",
      namespace: "ns-a",
      subject: "user-1",
      authorizedPartition: "part-1",
      generation: 1,
    },
    workspace: {
      workspaceId: "ws-1",
      projectId: "proj-1",
      name: "项目一",
      frameworkVersion: "3.3.5",
      lockVersion: "lock-1",
      locked: true,
      reportTime: "2026-12-31T00:00:00Z",
      internalNote: "DROP_WORKSPACE_FIELD",
    },
    application: {
      appId: "app-1",
      name: "应用一",
      env: "test",
      status: "ready",
      secretField: "DROP_APP_FIELD",
    },
    summary: {
      total: 3,
      ready: 2,
      warning: 1,
      failed: 0,
      text: "认证链接 https://u:W05_SECRET_PASS@example.invalid/x",
      privateDraft: "DROP_SUMMARY_FIELD",
    },
    totals: { total: 3, ready: 2, warning: 1, failed: 0, instances: 3 },
    sections: [
      {
        id: "sec-1",
        title: "概览",
        status: "ready",
        summary: "ok",
        items: [
          {
            id: "i1",
            label: "入口",
            value: "safe-value",
            status: "ready",
            source: "synthetic",
            observedAt: "2026-12-31T00:00:00Z",
            expiresAt: "2026-12-31T01:00:00Z",
            digest: "sha256:" + "a".repeat(64),
            extra: "DROP_ITEM_FIELD",
          },
        ],
        extraSection: "DROP_SECTION_FIELD",
      },
    ],
    items: [{ id: "i2", label: "实例", value: "safe-instance", status: "ready", source: "synthetic" }],
    evidence: [{ ref: "ev-1", kind: "diff", digest: "sha256:" + "b".repeat(64), purpose: "difference", observedAt: "2026-12-31T00:00:00Z" }],
    token: "W05_SYNTHETIC_TOKEN_NEVER_EXPORT",
    permissions: ["studio:admin"],
    source_trusted: true,
    unknownTop: "DROP_TOP_LEVEL_FIELD",
    ...overrides,
  };
}

function reportForContext(context, overrides = {}) {
  const base = makeReport();
  return {
    ...base,
    context: {
      workspaceId: context.workspaceId,
      appId: context.appId,
      env: context.env,
      clusterUid: context.clusterUid,
      namespace: context.namespace,
      subject: context.subject,
      authorizedPartition: context.authorizedPartition,
      generation: context.generation,
    },
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// AC01 字段白名单、脱敏投影、上下文代次与只读快照
// ---------------------------------------------------------------------------
test("AC01", "field-allowlist-and-redaction", () => {
  const result = adapter.adaptReport(makeReport(), { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(result.status === "current", `状态应为 current，实际 ${result.status}`);
  assert(result.readOnly === true && result.writable === false, "快照必须只读");
  assert(Array.isArray(result.actions) && result.actions.length === 0, "不应产生动作");
  const text = JSON.stringify(result);
  for (const raw of ["DROP_TOP_LEVEL_FIELD", "DROP_WORKSPACE_FIELD", "DROP_APP_FIELD", "DROP_SUMMARY_FIELD", "DROP_ITEM_FIELD", "DROP_SECTION_FIELD", "W05_SYNTHETIC_TOKEN_NEVER_EXPORT", "W05_SECRET_PASS", "studio:admin"]) {
    assert(!text.includes(raw), `输出不得包含原始/未知字段值: ${raw}`);
  }
  assert(result.snapshot.workspace.lockVersion === "lock-1", "白名单字段应保留");
  assert(result.snapshot.summary.text === "[REDACTED]", "敏感值文本必须脱敏");
  assert(result.redaction && result.redaction.rawValuesExported === false, "脱敏回执不得导出原值");
  assert(Array.isArray(result.redaction.removedFields) && result.redaction.removedFields.length >= 4, "应记录被移除字段");
  assert(result.redaction.removedFields.some((r) => r.path === "token" && r.reason === "SENSITIVE_KEY"), "敏感键需记录移除原因");
  assert(result.redaction.replacedValues.some((r) => r.path === "summary.text" && r.reason === "CREDENTIAL_URL"), "凭据 URL 需记录替换原因");
  const receipt = JSON.stringify(result.redaction);
  assert(!receipt.includes("W05_SYNTHETIC_TOKEN_NEVER_EXPORT") && !receipt.includes("W05_SECRET_PASS"), "回执只留路径与原因");
  assert(typeof result.redaction.receiptId === "string" && result.redaction.receiptId.length > 0, "回执应有稳定标识");
  return "白名单保留允许字段并丢弃未知字段，敏感键/凭据 URL 仅以路径原因回执";
});

test("AC01", "context-generation-validation", () => {
  const badGen = makeReport();
  badGen.context = { ...badGen.context, generation: 9 };
  const stale = adapter.adaptReport(badGen, { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(stale.status === "discarded" && stale.errorCode === "CONTEXT_GENERATION_MISMATCH", "代次不符必须丢弃");
  assert(stale.snapshot === null && stale.totals === null, "丢弃结果不携带正文/合计");

  const otherTarget = makeReport();
  otherTarget.context = { ...otherTarget.context, clusterUid: "cluster-uid-b", namespace: "ns-b" };
  const mismatch = adapter.adaptReport(otherTarget, { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(mismatch.status === "discarded" && mismatch.errorCode === "CONTEXT_MISMATCH", "目标上下文不符必须丢弃");
  assert(mismatch.snapshot === null && mismatch.totals === null, "错目标正文必须清空");

  const ok = adapter.adaptReport(makeReport(), { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(ok.contextGeneration && ok.contextGeneration.valid === true, "匹配代次应记录校验通过");
  return "代次不符/目标不符均返回 discarded 且无正文，匹配时记录 valid=true";
});

test("AC01", "readonly-snapshot-and-boundary", () => {
  const result = adapter.adaptReport(makeReport(), { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(result.kind === "StudioReadonlySnapshot", "结果类型应为只读快照");
  assert(result.page && result.page.pageId === "PAGE-027", "应声明只读页面 PAGE-027");
  assert(result.boundary && result.boundary.claimsLiveUiVerified === false, "不得宣称现场界面已验证");
  assert(result.boundary.testedBoundary === "local-contract-fixture", "边界应为本地契约夹具");
  const before = JSON.stringify(result.snapshot);
  const second = adapter.adaptReport(makeReport(), { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(JSON.stringify(second.snapshot) === before, "同输入同判定时刻快照应可重复");
  return "只读 PAGE-027 快照可重复，本地边界明确";
});

// ---------------------------------------------------------------------------
// AC02 拒绝未知格式，迟到结果不得复写其他目标
// ---------------------------------------------------------------------------
test("AC02", "unknown-format-rejected", () => {
  const unknown = adapter.adaptReport(makeReport({ schemaVersion: "2.0" }), { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(unknown.status === "unsupported_version", `未知主版本状态错误: ${unknown.status}`);
  assert(unknown.errorCode === "UNKNOWN_MAJOR_VERSION", "未知主版本错误码应为 UNKNOWN_MAJOR_VERSION");
  assert(unknown.snapshot === null && unknown.totals === null, "未知格式不得产生快照或合计");
  assert(unknown.supportedMajor === "1", "应声明支持主版本 1");

  const malformed = adapter.adaptReport(makeReport({ schemaVersion: "v1" }), { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(malformed.status === "invalid_format" && malformed.errorCode === "INVALID_FORMAT", "非法格式版本应为 invalid_format");
  const missing = adapter.adaptReport(makeReport({ schemaVersion: undefined }), { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(missing.status === "invalid_format", "缺少格式版本应为 invalid_format");
  const text = JSON.stringify(unknown);
  assert(!text.includes("W05_SECRET_PASS") && !text.includes("W05_SYNTHETIC_TOKEN_NEVER_EXPORT"), "格式错误不得回显输入敏感值");
  return "未知主版本/非法/缺失格式分别拒绝且无快照、无敏感值回显";
});

test("AC02", "late-result-target-mismatch", () => {
  const targetA = makeContext({ clusterUid: "cluster-uid-a", namespace: "ns-a" });
  const targetB = makeContext({ clusterUid: "cluster-uid-b", namespace: "ns-b" });
  const late = adapter.adaptReport(reportForContext(targetA, { reportRef: "ref-target-a", totals: { total: 99, ready: 99 } }), {
    context: targetB,
    now: "2026-12-31T00:30:00Z",
  });
  assert(late.status === "discarded", "迟到旧目标结果应丢弃");
  assert(late.errorCode === "CONTEXT_MISMATCH", "丢弃原因应为 CONTEXT_MISMATCH");
  assert(late.snapshot === null && late.totals === null, "旧目标结果不得携带正文/旧合计");
  const currentB = adapter.adaptReport(reportForContext(targetB, { reportRef: "ref-target-b", totals: { total: 2, ready: 2 } }), {
    context: targetB,
    now: "2026-12-31T00:30:00Z",
  });
  assert(currentB.status === "current" && currentB.totals.total === 2, "当前目标结果应正常");
  return "同一应用切换目标后，旧目标报告被丢弃且不携带旧合计";
});

// ---------------------------------------------------------------------------
// AC03 SV01 关闭业务服务离线打开：获准快照 / 空工作区 / 未知主版本
// ---------------------------------------------------------------------------
test("AC03", "sv01-offline-snapshot-empty-unknown", () => {
  const session = adapter.createReportSession({ context: makeContext(), offline: true, serviceAvailable: false });
  const historyReport = makeReport({
    reportRef: "ref-history",
    capturedAt: "2026-12-31T00:00:00Z",
    expiresAt: "2026-12-31T01:00:00Z",
  });
  const snapshot = session.openReport(historyReport, { now: "2026-12-31T02:00:00Z" });
  assert(snapshot.status === "history" && snapshot.freshness.state === "history", "过期快照应历史可读");
  assert(snapshot.snapshot !== null && snapshot.freshness.readable === true, "关闭服务时获准历史快照仍可读");
  const stateAfterSnapshot = session.getState();
  assert(stateAfterSnapshot.service.closed === true && stateAfterSnapshot.service.offline === true, "服务关闭/离线状态应记录");
  assert(stateAfterSnapshot.service.onlineRequests === 0, "离线回放不应发起在线请求");

  const empty = session.openReport(null, { now: "2026-12-31T02:00:01Z" });
  assert(empty.status === "empty" && empty.errorCode === null, "空工作区应为 empty 而非错误");
  assert(empty.snapshot === null && empty.totals === null, "空工作区无快照");
  assert(typeof empty.guidance === "string" && empty.guidance.includes("暂无"), "空态应提供获取报告说明");

  const unknown = session.openReport(makeReport({ schemaVersion: "2.0", reportRef: "ref-unknown" }), { now: "2026-12-31T02:00:02Z" });
  assert(unknown.status === "unsupported_version" && unknown.errorCode === "UNKNOWN_MAJOR_VERSION", "未知主版本应为格式错误");
  assert(unknown.snapshot === null && unknown.totals === null, "未知主版本不得显示正文");

  const invalid = session.openReport({ schemaVersion: "x" }, { now: "2026-12-31T02:00:03Z" });
  assert(invalid.status === "invalid_format", "格式错误应与空态/未知主版本区分");
  const state = session.getState();
  assert(state.accessRecords.length === 4, `应保存 4 条访问记录，实际 ${state.accessRecords.length}`);
  assert(state.accessRecords[0].status === "history" && state.accessRecords[1].status === "empty", "访问记录需保留顺序与状态");
  assert(state.accessRecords[2].status === "unsupported_version" && state.accessRecords[3].status === "invalid_format", "格式错误访问记录应区分");
  assert(state.page && state.page.pageId === "PAGE-027", "界面记录应保留只读页面标识");
  return "关闭业务服务时历史快照可读；空态/格式错误/未知主版本可区分；界面与 4 条访问记录已保存";
});

// ---------------------------------------------------------------------------
// AC04 SV02 快速切换目标、迟到结果、撤销读取权清屏
// ---------------------------------------------------------------------------
test("AC04", "sv02-switch-late-result-and-revoke", () => {
  const contextA = makeContext({ clusterUid: "cluster-uid-a", namespace: "ns-a" });
  const contextB = makeContext({ clusterUid: "cluster-uid-b", namespace: "ns-b" });
  const session = adapter.createReportSession({ context: contextA, offline: false, serviceAvailable: true, now: "2026-12-31T00:30:00Z" });
  const tokenA = session.beginRequest("target-a");
  const reportA = reportForContext(contextA, {
    reportRef: "ref-target-a",
    totals: { total: 99, ready: 99, warning: 0, failed: 0 },
    summary: { total: 99, ready: 99, warning: 0, failed: 0, text: "OLD_TARGET_A_DETAIL" },
    restrictedDetail: "RESTRICTED_OLD_DETAIL",
  });
  assert(tokenA && tokenA.generation === 1, "目标 A 请求代次应为 1");

  session.switchContext(contextB, { now: "2026-12-31T00:30:01Z" });
  const afterSwitch = session.getState();
  assert(afterSwitch.context.generation === 2, "切换目标后代次应递增");
  assert(afterSwitch.view.snapshot === null && afterSwitch.view.totals === null, "切换目标后应立即清屏");
  assert(afterSwitch.clearLog.some((r) => r.reason === "CONTEXT_SWITCH"), "应记录切换清屏");

  const tokenB = session.beginRequest("target-b");
  const reportB = reportForContext({ ...contextB, generation: afterSwitch.context.generation }, {
    reportRef: "ref-target-b",
    totals: { total: 2, ready: 2, warning: 0, failed: 0 },
    summary: { total: 2, ready: 2, warning: 0, failed: 0, text: "TARGET_B_DETAIL" },
    items: [{ id: "b1", label: "目标B实例", value: "TARGET_B_DETAIL", status: "ready", source: "synthetic" }],
  });
  const resultB = session.openReport(reportB, { token: tokenB, now: "2026-12-31T00:30:02Z" });
  assert(resultB.status === "current" && resultB.totals.total === 2, "目标 B 结果应被接受");
  const stateAfterB = session.getState();
  assert(stateAfterB.view.snapshot.summary.text === "TARGET_B_DETAIL", "当前正文应属于目标 B");

  const lateA = session.openReport(reportA, { token: tokenA, now: "2026-12-31T00:30:03Z" });
  assert(lateA.status === "discarded" && lateA.errorCode === "LATE_RESULT_STALE_CONTEXT", "目标 A 迟到响应应按陈旧代次丢弃");
  assert(lateA.snapshot === null && lateA.totals === null, "迟到响应不得返回旧正文/旧合计");
  const stateAfterLate = session.getState();
  assert(stateAfterLate.view.snapshot.summary.text === "TARGET_B_DETAIL", "迟到旧响应不得覆盖目标 B");
  assert(stateAfterLate.view.totals.total === 2, "旧合计不得覆盖当前合计");
  const serializedAfterLate = JSON.stringify(stateAfterLate);
  assert(!serializedAfterLate.includes("OLD_TARGET_A_DETAIL"), "不得残留旧目标详情");
  assert(!serializedAfterLate.includes("RESTRICTED_OLD_DETAIL"), "不得残留受限详情");
  assert(!serializedAfterLate.includes("99"), "不得残留旧合计 99");
  const seen = stateAfterLate.timeline.map((e) => e.event);
  assert(seen.includes("CONTEXT_SWITCH") && seen.includes("LATE_RESULT_DROPPED"), "应保留切换与迟到丢弃时序");
  assert(seen.indexOf("CONTEXT_SWITCH") < seen.indexOf("LATE_RESULT_DROPPED"), "迟到丢弃应在切换之后");
  const seqs = stateAfterLate.timeline.map((e) => e.sequence);
  assert(seqs.every((n, i) => i === 0 || n > seqs[i - 1]), "时序编号应严格递增");

  session.revokeRead({ now: "2026-12-31T00:30:04Z" });
  const afterRevoke = session.getState();
  assert(afterRevoke.permission.canRead === false && afterRevoke.permission.revoked === true, "撤销读取权后应禁止读取");
  assert(afterRevoke.view.status === "forbidden", "清屏后应为拒绝状态");
  assert(afterRevoke.view.snapshot === null && afterRevoke.view.totals === null, "撤销读取权后正文与合计必须清空");
  assert(afterRevoke.clearLog.some((r) => r.reason === "PERMISSION_REVOKED"), "应记录撤权清屏");
  const serializedAfterRevoke = JSON.stringify(afterRevoke);
  assert(!serializedAfterRevoke.includes("TARGET_B_DETAIL") && !serializedAfterRevoke.includes("OLD_TARGET_A_DETAIL"), "撤权后不得残留任何目标详情");
  const blocked = session.openReport(reportB, { now: "2026-12-31T00:30:05Z" });
  assert(blocked.status === "forbidden" && blocked.errorCode === "NO_READ_PERMISSION", "撤权后新读取必须拒绝");
  assert(blocked.snapshot === null && blocked.totals === null, "撤权后拒绝不得返回正文或统计");
  return "快速切换清屏、旧目标迟到丢弃不覆盖、撤权清屏且后续拒绝；时序与清屏记录已保留";
});

// ---------------------------------------------------------------------------
// AC05 SV03 到期前/到期时/到期后、无可信时间与同引用异内容
// ---------------------------------------------------------------------------
test("AC05", "sv03-expiry-boundaries", () => {
  const before = adapter.adaptReport(makeReport(), { context: makeContext(), now: "2026-12-31T00:59:59Z" });
  assert(before.status === "current" && before.freshness.state === "current", "到期前应为当前");
  assert(before.freshness.evaluatedAt === "2026-12-31T00:59:59.000Z", "应保留判定时刻");
  assert(before.freshness.readable === true && before.freshness.current === true, "到期前可读且为当前");

  const at = adapter.adaptReport(makeReport(), { context: makeContext(), now: "2026-12-31T01:00:00Z" });
  assert(at.status === "history" && at.freshness.state === "history", "到期时立即转为历史");
  assert(at.freshness.reason === "EXPIRED_AT_BOUNDARY", "到期边界原因应明确");
  assert(at.freshness.readable === true && at.freshness.current === false, "历史仍可读但不再当前");
  assert(at.snapshot !== null && at.freshness.capturedAt === "2026-12-31T00:00:00Z", "历史应保留历史时间与可读快照");

  const after = adapter.adaptReport(makeReport(), { context: makeContext(), now: "2026-12-31T01:00:01Z" });
  assert(after.status === "history" && after.freshness.reason === "EXPIRED_AFTER_BOUNDARY", "到期后应为历史");
  assert(after.freshness.evaluatedAt === "2026-12-31T01:00:01.000Z", "应保留到期后判定时刻");
  return "到期前 current、到期时与到期后立即 history；历史可读且保留判定时刻";
});

test("AC05", "sv03-missing-trusted-time", () => {
  const noNow = adapter.adaptReport(makeReport(), { context: makeContext(), now: null });
  assert(noNow.status === "unknown" && noNow.freshness.state === "unknown", "无可信判定时刻应标未知");
  assert(noNow.freshness.reason === "NO_TRUSTED_TIME", "无时间原因应明确");
  assert(noNow.freshness.evaluatedAt === null && noNow.freshness.realtime === false, "未知时间不得伪造判定时刻或实时");
  assert(noNow.freshness.label !== "刚刚核验" && !String(noNow.freshness.label).includes("刚刚"), "不得显示刚刚核验");

  const badNow = adapter.adaptReport(makeReport(), { context: makeContext(), now: "not-a-timestamp" });
  assert(badNow.status === "unknown" && badNow.freshness.reason === "NO_TRUSTED_TIME", "非法判定时刻应为未知");
  const noExpiry = adapter.adaptReport(makeReport({ expiresAt: undefined }), { context: makeContext(), now: "2026-12-31T00:30:00Z" });
  assert(noExpiry.status === "unknown" && noExpiry.freshness.reason === "MISSING_VALIDITY_TIME", "缺有效期时间应标未知");
  assert(noExpiry.freshness.readable === true && noExpiry.freshness.realtime === false, "未知时效仍只读可读且不伪实时");
  return "无可信时间/非法时间/缺有效期均标 unknown，禁止显示刚刚核验";
});

test("AC05", "sv03-same-reference-conflict", () => {
  const session = adapter.createReportSession({ context: makeContext(), now: "2026-12-31T00:30:00Z" });
  const first = session.openReport(makeReport({
    reportRef: "ref-conflict",
    summary: { total: 3, ready: 2, warning: 1, failed: 0, text: "FIRST_REPORT_TEXT" },
    totals: { total: 3, ready: 2, warning: 1, failed: 0, instances: 3 },
  }), { now: "2026-12-31T00:30:00Z" });
  assert(first.status === "current" && first.totals.total === 3, "首个引用内容应被接受");

  const conflictReport = makeReport({
    reportRef: "ref-conflict",
    summary: { total: 99, ready: 0, warning: 99, failed: 0, text: "INCOMING_CONFLICT_SECRET" },
    totals: { total: 99, ready: 0, warning: 99, failed: 0, instances: 99 },
    restrictedDetail: "INCOMING_CONFLICT_DETAIL",
  });
  const conflict = session.openReport(conflictReport, { now: "2026-12-31T00:30:05Z" });
  assert(conflict.status === "conflict" && conflict.quarantined === true, "同引用异内容应隔离为 conflict");
  assert(conflict.errorCode === "SAME_REFERENCE_CONFLICT", "冲突错误码应明确");
  assert(conflict.snapshot === null && conflict.totals === null, "冲突结果不得返回正文/合计");
  assert(conflict.freshness.evaluatedAt === "2026-12-31T00:30:05.000Z", "冲突判定应保留判定时刻");
  const state = session.getState();
  assert(state.view.snapshot.summary.text === "FIRST_REPORT_TEXT", "冲突不得覆盖既有有效快照");
  assert(state.view.totals.total === 3, "既有合计应保持");
  assert(state.conflictQueue.length === 1 && state.conflictQueue[0].reason === "SAME_REFERENCE_DIFFERENT_CONTENT", "冲突应进入隔离队列");
  assert(state.conflictQueue[0].existingFingerprint !== state.conflictQueue[0].incomingFingerprint, "冲突记录应保存不同内容指纹");
  const serialized = JSON.stringify(state);
  assert(!serialized.includes("INCOMING_CONFLICT_SECRET") && !serialized.includes("INCOMING_CONFLICT_DETAIL"), "冲突隔离不得带出原内容");
  const conflictMeta = JSON.stringify(conflict.conflict || {});
  assert(!conflictMeta.includes("INCOMING_CONFLICT_SECRET"), "冲突元数据不得泄露内容");
  return "同引用异内容被隔离，保留既有快照与合计，冲突队列仅保留引用和内容指纹";
});

if (failures.length > 0) {
  console.error(`W05 contract failures: ${failures.length}`);
  for (const f of failures) console.error(`- ${f}`);
  process.exitCode = 1;
} else {
  console.error(`W05 contract passed: ${caseCount} cases`);
}
