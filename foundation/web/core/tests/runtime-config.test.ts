import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  DEFAULT_ENTRY_MANIFEST,
  RUNTIME_CONFIG_SCHEMA_VERSION,
  canonicalConfig,
  digestRuntimeConfig,
  findCredentialField,
  isSafeSitePath,
  validateRuntimeConfig,
  type RuntimeConfig,
} from '../src/index';

const validRaw = (): Record<string, unknown> => ({
  schemaVersion: '1.0',
  appId: 'sandbox-web',
  configVersion: '2026.12.30-1',
  apiBase: '/',
  loginPath: '/login',
  featureFlags: { baseRuntime: true, probeRefresh: false },
});

describe('公开运行配置校验', () => {
  it('接受合规配置并规范化字段', () => {
    const result = validateRuntimeConfig({ ...validRaw(), apiBase: '/' }, DEFAULT_ENTRY_MANIFEST);
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.config.apiBase).toBe('/');
    expect(result.config.featureFlags).toEqual({ baseRuntime: true, probeRefresh: false });
  });

  it('拒绝缺失配置与缺失必填字段', () => {
    expect(validateRuntimeConfig(null, DEFAULT_ENTRY_MANIFEST)).toMatchObject({ ok: false, code: 'CONFIG_MISSING' });
    expect(validateRuntimeConfig({}, DEFAULT_ENTRY_MANIFEST)).toMatchObject({ ok: false, code: 'CONFIG_MISSING' });
    const raw = validRaw();
    delete raw.featureFlags;
    expect(validateRuntimeConfig(raw, DEFAULT_ENTRY_MANIFEST)).toMatchObject({ ok: false, code: 'CONFIG_MISSING' });
  });

  it('拒绝未知顶层键和未知开关', () => {
    expect(validateRuntimeConfig({ ...validRaw(), extra: true }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
      ok: false,
      code: 'CONFIG_UNKNOWN_KEY',
    });
    expect(validateRuntimeConfig({ ...validRaw(), featureFlags: { unregistered: true } }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
      ok: false,
      code: 'CONFIG_FLAG_NOT_ALLOWED',
    });
  });

  it('拒绝凭据字段（含嵌套）', () => {
    expect(findCredentialField({ ...validRaw(), apiToken: 'x' })).toBe('apiToken');
    expect(findCredentialField({ featureFlags: { secretFlag: true } })).toBe('featureFlags.secretFlag');
    expect(validateRuntimeConfig({ ...validRaw(), password: 'x' }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
      ok: false,
      code: 'CONFIG_CREDENTIAL_FIELD',
    });
  });

  it('拒绝不兼容版本与非登记应用', () => {
    expect(validateRuntimeConfig({ ...validRaw(), schemaVersion: '2.0' }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
      ok: false,
      code: 'CONFIG_VERSION_UNSUPPORTED',
    });
    expect(validateRuntimeConfig({ ...validRaw(), appId: 'other-app' }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
      ok: false,
      code: 'CONFIG_APP_NOT_ALLOWED',
    });
  });

  it('拒绝外域、协议相对路径、穿越路径和未登记路径', () => {
    for (const apiBase of ['https://evil.example', '//evil.example', '/\\evil', '/api/../admin', '/api/%2e%2e/x', '/api?x=1']) {
      expect(isSafeSitePath(apiBase)).toBe(false);
      expect(validateRuntimeConfig({ ...validRaw(), apiBase }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
        ok: false,
        code: 'CONFIG_PATH_INVALID',
      });
    }
    expect(validateRuntimeConfig({ ...validRaw(), apiBase: '/other' }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
      ok: false,
      code: 'CONFIG_PATH_NOT_ALLOWED',
    });
    expect(validateRuntimeConfig({ ...validRaw(), loginPath: '/outside' }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
      ok: false,
      code: 'CONFIG_PATH_NOT_ALLOWED',
    });
  });

  it('拒绝非布尔开关值', () => {
    expect(validateRuntimeConfig({ ...validRaw(), featureFlags: { baseRuntime: 'yes' } }, DEFAULT_ENTRY_MANIFEST)).toMatchObject({
      ok: false,
      code: 'CONFIG_FLAG_INVALID',
    });
  });

  it('正反例夹具与公开 Schema 保持同一结论', () => {
    const here = path.dirname(fileURLToPath(import.meta.url));
    const folder = path.resolve(here, '../schema/examples');
    const expected: Record<string, string | true> = {
      'valid-a.json': true,
      'valid-b.json': true,
      'invalid-missing-required.json': 'CONFIG_MISSING',
      'invalid-unknown-key.json': 'CONFIG_UNKNOWN_KEY',
      'invalid-external.json': 'CONFIG_PATH_INVALID',
      'invalid-credential.json': 'CONFIG_CREDENTIAL_FIELD',
      'invalid-version.json': 'CONFIG_VERSION_UNSUPPORTED',
      'invalid-unknown-flag.json': 'CONFIG_FLAG_NOT_ALLOWED',
    };
    for (const [name, want] of Object.entries(expected)) {
      const raw = JSON.parse(readFileSync(path.join(folder, name), 'utf8'));
      const result = validateRuntimeConfig(raw, DEFAULT_ENTRY_MANIFEST);
      if (want === true) expect(result.ok, name).toBe(true);
      else expect(result, name).toMatchObject({ ok: false, code: want });
    }
  });
});

describe('唯一公开配置 Schema 与摘要', () => {
  it('Schema 文件与运行时版本一致并保持严格', () => {
    const here = path.dirname(fileURLToPath(import.meta.url));
    const schemaPath = path.resolve(here, '../schema/runtime-config.schema.json');
    const schema = JSON.parse(readFileSync(schemaPath, 'utf8'));
    expect(schema.$id).toBe('urn:hh:web:runtime-config:1.0');
    expect(schema.additionalProperties).toBe(false);
    expect(schema.properties.schemaVersion.const).toBe(RUNTIME_CONFIG_SCHEMA_VERSION);
    expect(schema.required).toEqual([
      'schemaVersion',
      'appId',
      'configVersion',
      'apiBase',
      'loginPath',
      'featureFlags',
    ]);
    expect(schema.properties.featureFlags.additionalProperties.type).toBe('boolean');
  });

  it('同一配置摘要稳定，配置版本变化摘要变化', async () => {
    const one = validateRuntimeConfig(validRaw(), DEFAULT_ENTRY_MANIFEST);
    const two = validateRuntimeConfig({ ...validRaw(), featureFlags: { probeRefresh: false, baseRuntime: true } }, DEFAULT_ENTRY_MANIFEST);
    const changed = validateRuntimeConfig({ ...validRaw(), configVersion: '2026.12.30-2' }, DEFAULT_ENTRY_MANIFEST);
    expect(one.ok && two.ok && changed.ok).toBe(true);
    if (!one.ok || !two.ok || !changed.ok) return;
    expect(canonicalConfig(one.config)).toBe(canonicalConfig(two.config));
    expect(await digestRuntimeConfig(one.config)).toBe(await digestRuntimeConfig(two.config));
    expect(await digestRuntimeConfig(one.config)).not.toBe(await digestRuntimeConfig(changed.config));
    expect(await digestRuntimeConfig(one.config as RuntimeConfig)).toMatch(/^[0-9a-f]{64}$/);
  });
});