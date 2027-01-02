#!/usr/bin/env node
/**
 * TASK-R04 真实 BFF 上的 Web SDK 契约检查（Node 环境），补充浏览器无法直接观察的
 * 旧请求丢弃、非法来源、未登记动作、无令牌接口与错误码映射断言。
 */
import fs from 'node:fs';

const sdkModulePath = process.argv[2];
const baseA = process.env.R04_BASE_A;
const baseB = process.env.R04_BASE_B;
const configA = process.env.R04_CONFIG_A;
const configB = process.env.R04_CONFIG_B;
const outputPath = process.argv[3];
if (!sdkModulePath || !baseA || !baseB || !configA || !configB || !outputPath) {
  throw new Error('usage: sdk-node-test.mjs <sdk-core.mjs> <output.json>');
}
const sdkmod = await import(new URL(`file://${sdkModulePath}`).href);
const { createPlatformSdk, PLATFORM_API_MAP, ACTION_REGISTRY, CONSUMER_RUNTIME_MANIFEST } = sdkmod;

const cases = [];
function record(group, name, passed, detail) {
  cases.push({ group, name, passed: Boolean(passed), detail: String(detail).slice(0, 600) });
}
function assert(group, name, condition, detail) {
  record(group, name, condition, detail);
}
function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

function makeJarFetch(base) {
  const jar = { cookie: '' };
  const impl = async (input, init = {}) => {
    const url = new URL(String(input), base).toString();
    const headers = new Headers(init.headers || {});
    if (jar.cookie) headers.set('Cookie', jar.cookie);
    const response = await fetch(url, { ...init, headers, redirect: 'manual' });
    const setCookies = typeof response.headers.getSetCookie === 'function'
      ? response.headers.getSetCookie()
      : ([response.headers.get('set-cookie')].filter(Boolean));
    for (const line of setCookies) {
      const match = /hh_r04_session=([^;]*)/.exec(line);
      if (match) jar.cookie = match[1] ? `hh_r04_session=${match[1]}` : '';
    }
    return response;
  };
  return { fetchImpl: impl, jar };
}

async function control(base, body) {
  const response = await fetch(`${base}/__fixture/state`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  return response.json();
}
async function reset(base) {
  const response = await fetch(`${base}/__fixture/reset`, { method: 'POST' });
  return response.json();
}
async function state(base) {
  const response = await fetch(`${base}/__fixture/state`);
  const payload = await response.json();
  return { state: payload };
}
function makeSdk(base, extra = {}) {
  const { fetchImpl } = makeJarFetch(base);
  return createPlatformSdk({
    entryId: extra.entryId || 'webA',
    poolId: 'P',
    allowedIssuerOrigins: extra.issuers || ['https://id-a.example.invalid'],
    extendedLogoutEnabled: true,
    origin: base,
    fetchImpl,
    ...extra,
  });
}
async function bootstrapA(sdk) {
  const cfg = await sdk.loadRuntimeConfig();
  if (cfg.status !== 'ok') return { stage: 'config', result: cfg };
  const login = await sdk.login();
  if (login.status !== 'ok') return { stage: 'login', result: login };
  const session = await sdk.loadSession();
  if (session.status !== 'ok') return { stage: 'session', result: session };
  const entries = await sdk.loadEntries();
  if (entries.status !== 'ok') return { stage: 'entries', result: entries };
  const entered = await sdk.enterEntry(entries.data[0]);
  if (!entered) return { stage: 'entry', result: sdk.getSnapshot() };
  return { stage: 'ready', result: null };
}

try {
  // ---------- AC01 ----------
  await reset(baseA);
  await reset(baseB);
  {
    const a = makeSdk(baseA);
    const cfgA = await a.loadRuntimeConfig();
    const b = makeSdk(baseB, { entryId: 'webB', issuers: ['https://id-b.example.invalid'] });
    const cfgB = await b.loadRuntimeConfig();
    assert('AC01', 'sdk-independent-runtime-config-a-b',
      cfgA.status === 'ok' && cfgB.status === 'ok'
      && cfgA.data.config.appId === 'app-a' && cfgA.data.config.configVersion === 'cfg-a-1'
      && cfgB.data.config.appId === 'app-b' && cfgB.data.config.configVersion === 'cfg-b-1'
      && cfgA.data.config.featureFlags.probeRefresh === true && cfgB.data.config.featureFlags.probeRefresh === false,
      `A=${cfgA.data?.config?.configVersion}/${cfgA.data?.config?.appId} B=${cfgB.data?.config?.configVersion}/${cfgB.data?.config?.appId}`);
    assert('AC01', 'sdk-explicit-resource-map-contract',
      Object.keys(PLATFORM_API_MAP).length === 11
      && Object.keys(ACTION_REGISTRY).length === 6
      && PLATFORM_API_MAP['API-035'].path === '/v1/uploads'
      && PLATFORM_API_MAP['API-038'].path === '/v1/dictionary'
      && a.getResourceMap().components.upload === 'CMP-011'
      && a.getResourceMap().components.detail === 'CMP-007'
      && a.getResourceMap().components.launcher === 'CMP-004',
      `operations=${Object.keys(PLATFORM_API_MAP).length} actions=${Object.keys(ACTION_REGISTRY).length}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    const boot = await bootstrapA(a);
    let ok = boot.stage === 'ready';
    let detail = JSON.stringify(boot.stage);
    if (ok) {
      const snap = a.getSnapshot();
      ok = snap.phase === 'ready' && snap.session?.poolId === 'P' && snap.session?.userId === 'u-a-p'
        && snap.activeEntry?.entryId === 'webA' && snap.context?.tenantId === 'T-A'
        && snap.dictionary.filter((item) => item.kind === 'resource').length === 3
        && snap.dictionaryTotal === 4;
      detail = `phase=${snap.phase} pool=${snap.session?.poolId} resources=${snap.dictionary.filter((i) => i.kind === 'resource').length} total=${snap.dictionaryTotal}`;
      const upload = await a.uploadFile({ name: 'node-a.txt', type: 'text/plain', bytes: new TextEncoder().encode('hello-node-r04-A') }, { idempotencyKey: 'node-upload-a-1' });
      const bind = upload.status === 'ok'
        ? await a.bindReference({ objectId: upload.data.objectId, ownerRef: 'node-owner', purpose: 'view', expectedVersion: 1, idempotencyKey: 'node-bind-a-1' })
        : upload;
      const download = bind.status === 'ok'
        ? await a.downloadReference({ refId: bind.data.refId, purpose: 'view' })
        : bind;
      ok = ok && upload.status === 'ok' && bind.status === 'ok' && download.status === 'ok'
        && bind.data.version === 2 && download.data.text === 'hello-node-r04-A'
        && a.getResourceMap().resources.length === 3;
      detail += ` upload=${upload.status} bind=${bind.status} download=${download.status} value=${download.data?.text}`;
    }
    assert('AC01', 'sdk-login-context-dictionary-attach-flow', ok, detail);
  }
  {
    // 五条合成资源：A 3 条 + B 2 条，分别由各自 BFF 返回且资源映射显式输出
    await reset(baseA);
    await reset(baseB);
    const a = makeSdk(baseA);
    const bootA = await bootstrapA(a);
    const b = makeSdk(baseB, { entryId: 'webB', issuers: ['https://id-b.example.invalid'] });
    const bootB = await bootstrapA(b);
    const countA = bootA.stage === 'ready' ? a.getResourceMap().resources.length : -1;
    const countB = bootB.stage === 'ready' ? b.getResourceMap().resources.length : -1;
    assert('AC01', 'sdk-five-synthetic-resources-explicit-map',
      countA === 3 && countB === 2 && countA + countB === 5
      && a.getResourceMap().resources.every((item) => item.appId === 'app-a')
      && b.getResourceMap().resources.every((item) => item.appId === 'app-b'),
      `A=${countA} B=${countB} total=${countA + countB}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    const boot = await bootstrapA(a);
    const oldContext = a.getSnapshot().context?.contextRef || '';
    const loginQ = await a.switchPool('Q');
    let ok = boot.stage === 'ready' && loginQ.status === 'ok' && loginQ.data.redirect.includes('/Q/authorize');
    const sessQ = ok ? await a.loadSession() : loginQ;
    const entriesQ = sessQ.status === 'ok' ? await a.loadEntries() : sessQ;
    const enteredQ = entriesQ.status === 'ok' ? await a.enterEntry(entriesQ.data[0]) : false;
    const snap = a.getSnapshot();
    ok = ok && sessQ.status === 'ok' && sessQ.data.poolId === 'Q' && sessQ.data.userId === 'u-a-q'
      && entriesQ.status === 'ok' && entriesQ.data[0].tenantId === 'T-AQ'
      && enteredQ && snap.context?.contextRef !== oldContext && snap.context?.entryId === 'webA' && snap.phase === 'ready';
    assert('AC01', 'sdk-switch-pool-rebuilds-identity',
      ok, `old=${oldContext} new=${snap.context?.contextRef} pool=${snap.session?.poolId} user=${snap.session?.userId} tenant=${snap.activeEntry?.tenantId}`);
  }

  // ---------- AC02 ----------
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    await bootstrapA(a);
    const before = (await state(baseA)).state;
    const unknown = a.authorizeAction('billing.write');
    const crossOrigin = a.validateOrigin('https://evil.example.invalid');
    const upload = await a.uploadFile({ name: 'origin.txt', type: 'text/plain', bytes: new TextEncoder().encode('origin') }, { idempotencyKey: 'origin-upload-1' });
    const wrongOrigin = upload.status === 'ok'
      ? await a.bindReference({ objectId: upload.data.objectId, ownerRef: 'o', purpose: 'view', expectedVersion: 1, idempotencyKey: 'origin-bind-1', origin: 'https://evil.example.invalid' })
      : upload;
    const after = (await state(baseA)).state;
    assert('AC02', 'sdk-unregistered-action-illegal-origin-rejected',
      unknown.allowed === false && unknown.code === 'UNREGISTERED_ACTION'
      && crossOrigin.allowed === false && crossOrigin.code === 'ORIGIN_MISMATCH'
      && wrongOrigin.status === 'rejected' && wrongOrigin.code === 'ORIGIN_MISMATCH'
      && after.writes.reference === before.writes.reference,
      `unknown=${unknown.code} cross=${crossOrigin.code} write=${wrongOrigin.status}/${wrongOrigin.code} refWrites=${before.writes.reference}->${after.writes.reference}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    await bootstrapA(a);
    const keys = Object.keys(a);
    const badKeys = keys.filter((key) => /token|csrf|secret|credential|authorization|bearer/i.test(key));
    const snapshotText = JSON.stringify(a.getSnapshot());
    const stateText = JSON.stringify({ map: a.getResourceMap(), config: a.getRuntimeConfig() });
    assert('AC02', 'sdk-no-token-accessor-no-sensitive-leak',
      badKeys.length === 0 && !keys.includes('csrf')
      && !snapshotText.includes('csrf-r04-') && !stateText.includes('csrf-r04-')
      && !/'csrf'/.test(snapshotText) && !/"csrf"/.test(stateText),
      `publicKeys=${keys.length} bad=${badKeys.join(',')}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    await bootstrapA(a);
    await control(baseA, { sessionExpired: true });
    const expired = await a.loadDictionary({ kind: 'resource' });
    const snapExpired = a.getSnapshot();
    const cleared = expired.status === 'expired'
      && snapExpired.phase === 'expired'
      && snapExpired.session === null && snapExpired.dictionary.length === 0 && snapExpired.files.length === 0
      && String(snapExpired.requestId).startsWith('req-r04-a');
    await control(baseA, { sessionExpired: false });
    a.returnToEntry();
    const boot = await bootstrapA(a);
    const recovered = boot.stage === 'ready' && a.getSnapshot().phase === 'ready' && a.getSnapshot().dictionary.length === 4;
    assert('AC02', 'sdk-expired-session-clears-body-and-recovers',
      cleared && recovered, `expired=${expired.status}/${expired.code} req=${snapExpired.requestId} recover=${boot.stage}/${a.getSnapshot().phase}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    await a.loadRuntimeConfig();
    await a.login();
    await a.loadSession();
    await control(baseA, { badEntry: true });
    const entries = await a.loadEntries();
    const entered = entries.status === 'ok' ? await a.enterEntry(entries.data[0]) : false;
    const snap = a.getSnapshot();
    const failed = entries.status === 'ok' && entries.data[0].entryId === 'webX' && !entered
      && snap.phase === 'error' && /^req-r04-a-/.test(snap.error?.requestId || '')
      && snap.dictionary.length === 0;
    await control(baseA, { badEntry: false });
    await a.reload();
    const after = a.getSnapshot();
    assert('AC02', 'sdk-wrong-entry-404-request-id-and-recover',
      failed && after.phase === 'ready' && after.activeEntry?.entryId === 'webA',
      `entryError=${snap.error?.requestId} after=${after.phase}/${after.activeEntry?.entryId}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    const boot = await bootstrapA(a);
    await control(baseA, { failNext: 'dictionary' });
    await a.loadDictionary();
    const failedSnap = a.getSnapshot();
    const failed = boot.stage === 'ready' && failedSnap.phase === 'error'
      && String(failedSnap.error?.requestId || '').startsWith('req-r04-a-dict-fail-')
      && failedSnap.dictionary.length === 0;
    await a.reload();
    const recovered = a.getSnapshot().phase === 'ready' && a.getSnapshot().dictionary.length === 4;
    assert('AC02', 'sdk-dictionary-load-failure-retry',
      failed && recovered, `failed=${failedSnap.error?.code}/${failedSnap.error?.requestId} recovered=${a.getSnapshot().phase}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    await bootstrapA(a);
    await control(baseA, { role: 'viewer' });
    const upload = await a.uploadFile({ name: 'denied.txt', bytes: new TextEncoder().encode('x') }, { idempotencyKey: 'denied-upload-1' });
    const snap = a.getSnapshot();
    const denied = upload.status === 'denied' && snap.phase === 'denied'
      && snap.session === null && snap.dictionary.length === 0 && snap.files.length === 0;
    a.returnToEntry();
    const returned = a.getSnapshot().phase === 'anonymous' && a.getSnapshot().dictionary.length === 0;
    assert('AC02', 'sdk-role-revoked-denied-clears-body-and-returns',
      denied && returned, `upload=${upload.status}/${upload.code} phase=${snap.phase} returned=${a.getSnapshot().phase}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    await bootstrapA(a);
    await control(baseA, { uploadDisconnectOnce: true });
    const key = 'unknown-upload-1';
    const first = await a.uploadFile({ name: 'drop.txt', type: 'text/plain', bytes: new TextEncoder().encode('drop-body') }, { idempotencyKey: key });
    const afterFirst = (await state(baseA)).state;
    const unknownSnap = a.getSnapshot();
    assert('AC02', 'sdk-write-unknown-no-auto-retry',
      first.status === 'unknown' && first.code === 'WRITE_UNKNOWN'
      && afterFirst.uploadWrites === 1 && unknownSnap.unknownWrite?.code === 'WRITE_UNKNOWN'
      && unknownSnap.files.some((file) => file.status === 'interrupted'),
      `status=${first.status}/${first.code} writes=${afterFirst.uploadWrites}`);
    const retry = await a.uploadFile({ name: 'drop.txt', type: 'text/plain', bytes: new TextEncoder().encode('drop-body') }, { idempotencyKey: key });
    const afterRetry = (await state(baseA)).state;
    assert('AC02', 'sdk-write-unknown-retry-same-key-no-extra-write',
      retry.status === 'ok' && afterRetry.uploadWrites === 1 && a.getSnapshot().files.some((file) => file.status === 'done'),
      `retry=${retry.status} writes=${afterRetry.uploadWrites} object=${retry.data?.objectId}`);
  }

  // ---------- AC03 ----------
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    const first = await a.loadRuntimeConfig();
    const defaultConfigA = JSON.parse(fs.readFileSync(configA, 'utf8'));
    const changed = { ...defaultConfigA, configVersion: 'cfg-a-2', featureFlags: { baseRuntime: true, probeRefresh: false } };
    await control(baseA, { runtimeConfig: changed });
    const reloaded = await a.loadRuntimeConfig();
    const switched = first.status === 'ok' && reloaded.status === 'ok'
      && reloaded.data.config.configVersion === 'cfg-a-2'
      && reloaded.data.config.featureFlags.probeRefresh === false
      && a.getSnapshot().phase === 'anonymous';
    await control(baseA, { runtimeConfig: { ...defaultConfigA, apiBase: 'https://evil.example' } });
    const illegalOrigin = await a.loadRuntimeConfig();
    await control(baseA, { runtimeConfig: { ...defaultConfigA, appId: 'evil-app' } });
    const illegalApp = await a.loadRuntimeConfig();
    await control(baseA, { runtimeConfig: defaultConfigA });
    const restored = await a.loadRuntimeConfig();
    assert('AC03', 'sdk-config-switch-without-rebuild-and-illegal-source-rejected',
      switched && illegalOrigin.status === 'failed' && illegalOrigin.code === 'CONFIG_PATH_INVALID'
      && illegalApp.status === 'failed' && illegalApp.code === 'CONFIG_APP_NOT_ALLOWED'
      && restored.status === 'ok' && restored.data.config.configVersion === 'cfg-a-1',
      `switch=${switched} origin=${illegalOrigin.code} app=${illegalApp.code} restored=${restored.status}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    await bootstrapA(a);
    await control(baseA, { failNext: 'upload_413' });
    const tooLarge = await a.uploadFile({ name: 'big.txt', bytes: new TextEncoder().encode('big') }, { idempotencyKey: 'too-large-1' });
    await control(baseA, { failNext: 'upload_429' });
    const quota = await a.uploadFile({ name: 'quota.txt', bytes: new TextEncoder().encode('quota') }, { idempotencyKey: 'quota-1' });
    const uploadOk = await a.uploadFile({ name: 'conflict.txt', bytes: new TextEncoder().encode('conflict') }, { idempotencyKey: 'conflict-1' });
    const conflict = uploadOk.status === 'ok'
      ? await a.bindReference({ objectId: uploadOk.data.objectId, ownerRef: 'o', purpose: 'view', expectedVersion: 99, idempotencyKey: 'conflict-bind-1' })
      : uploadOk;
    assert('AC03', 'sdk-http-error-code-mapping',
      tooLarge.status === 'failed' && tooLarge.code === 'TOO_LARGE'
      && quota.status === 'failed' && quota.code === 'QUOTA'
      && conflict.status === 'conflict' && conflict.code === 'CONFLICT'
      && /^req-r04-a-/.test(tooLarge.requestId || '') && /^req-r04-a-/.test(quota.requestId || ''),
      `413=${tooLarge.code} 429=${quota.code} 409=${conflict.status}/${conflict.code}`);
  }
  {
    await reset(baseA);
    let delayFirst = true;
    const baseFetch = makeJarFetch(baseA);
    const wrapped = async (input, init) => {
      const url = String(input);
      if (url.includes('/v1/dictionary') && delayFirst) {
        delayFirst = false;
        await sleep(350);
      }
      return baseFetch.fetchImpl(input, init);
    };
    const a = createPlatformSdk({
      entryId: 'webA', poolId: 'P', allowedIssuerOrigins: ['https://id-a.example.invalid'],
      extendedLogoutEnabled: true, origin: baseA, fetchImpl: wrapped,
    });
    await bootstrapA(a);
    delayFirst = true;
    const first = a.loadDictionary({ kind: 'resource', page: 1, size: 20 });
    await sleep(20);
    const second = a.loadDictionary({ kind: 'notice', page: 1, size: 20 });
    const [r1, r2] = await Promise.all([first, second]);
    const snap = a.getSnapshot();
    assert('AC03', 'sdk-stale-response-dropped',
      r1.status === 'stale' && r1.stale === true && r2.status === 'ok'
      && snap.dictionary.length === 1 && snap.dictionary[0].kind === 'notice',
      `first=${r1.status} second=${r2.status} storedKind=${snap.dictionary.map((i) => i.kind).join(',')}`);
  }
  {
    await reset(baseA);
    const a = makeSdk(baseA);
    const boot = await bootstrapA(a);
    const logout = await a.logout('node-logout-1');
    const snap = a.getSnapshot();
    const revokeAfterLogout = await a.revoke();
    assert('AC02', 'sdk-logout-clears-session',
      boot.stage === 'ready' && logout.status === 'ok' && logout.data?.status === 'ENDED'
      && snap.phase === 'anonymous' && snap.session === null && snap.context === null
      && revokeAfterLogout.status === 'rejected',
      `logout=${logout.status} phase=${snap.phase} revokeAfter=${revokeAfterLogout.status}`);
  }
} catch (error) {
  record('AC01', 'sdk-node-test-uncaught', false, `${error && error.stack ? error.stack : error}`);
}

const passed = cases.filter((item) => item.passed).length;
const result = {
  ok: cases.length > 0 && passed === cases.length && cases.every((item) => item.passed),
  total: cases.length,
  passed,
  cases,
};
fs.writeFileSync(outputPath, JSON.stringify(result, null, 2) + '\n', 'utf8');
process.stdout.write(`SDK node checks: ${passed}/${cases.length}\n`);
if (!result.ok) {
  for (const item of cases.filter((entry) => !entry.passed)) process.stderr.write(`FAIL ${item.group} ${item.name}: ${item.detail}\n`);
  process.exit(1);
}
