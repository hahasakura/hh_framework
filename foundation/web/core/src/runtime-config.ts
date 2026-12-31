import { entryRule, type EntryManifest } from './entry-manifest';

export const RUNTIME_CONFIG_SCHEMA_VERSION = '1.0' as const;

export const RUNTIME_CONFIG_KEYS = [
  'schemaVersion',
  'appId',
  'configVersion',
  'apiBase',
  'loginPath',
  'featureFlags',
] as const;

const SENSITIVE_KEY = /(password|passwd|secret|token|authorization|credential|api[-_]?key|private[-_]?key|bearer|cookie)/i;
const APP_ID = /^[a-z0-9][a-z0-9-]{0,63}$/;
const CONFIG_VERSION = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

export interface RuntimeConfig {
  schemaVersion: typeof RUNTIME_CONFIG_SCHEMA_VERSION;
  appId: string;
  configVersion: string;
  apiBase: string;
  loginPath: string;
  featureFlags: Readonly<Record<string, boolean>>;
}

export type ConfigErrorCode =
  | 'CONFIG_MISSING'
  | 'CONFIG_INVALID'
  | 'CONFIG_UNKNOWN_KEY'
  | 'CONFIG_CREDENTIAL_FIELD'
  | 'CONFIG_VERSION_UNSUPPORTED'
  | 'CONFIG_APP_NOT_ALLOWED'
  | 'CONFIG_PATH_INVALID'
  | 'CONFIG_PATH_NOT_ALLOWED'
  | 'CONFIG_FLAG_INVALID'
  | 'CONFIG_FLAG_NOT_ALLOWED'
  | 'CONFIG_UNAVAILABLE'
  | 'CONFIG_REQUEST_FAILED';

export interface ValidationFailure {
  ok: false;
  code: ConfigErrorCode;
  message: string;
}

export interface ValidationSuccess {
  ok: true;
  config: RuntimeConfig;
}

export type ValidationResult = ValidationFailure | ValidationSuccess;

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

/** Reject any credential-like field name at any depth before generic unknown-key handling. */
export function findCredentialField(value: unknown, path = ''): string | undefined {
  if (Array.isArray(value)) {
    for (let index = 0; index < value.length; index += 1) {
      const found = findCredentialField(value[index], `${path}[${index}]`);
      if (found) return found;
    }
    return undefined;
  }
  if (!isPlainObject(value)) return undefined;
  for (const [key, child] of Object.entries(value)) {
    const childPath = path ? `${path}.${key}` : key;
    if (SENSITIVE_KEY.test(key)) return childPath;
    const nested = findCredentialField(child, childPath);
    if (nested) return nested;
  }
  return undefined;
}

export function normalizeSitePath(value: string): string {
  // 逐字符裁剪尾部斜杠，避免回溯型正则在超长输入上出现多项式耗时
  if (value.length <= 1) return value;
  let end = value.length;
  while (end > 0 && value.charCodeAt(end - 1) === 0x2f) end -= 1;
  return value.slice(0, end);
}

/** Same-origin absolute site path; rejects schemes, protocol-relative, backslashes and traversal. */
export function isSafeSitePath(value: unknown): value is string {
  if (typeof value !== 'string' || value.length === 0 || value.length > 256) return false;
  if (!value.startsWith('/') || value.startsWith('//')) return false;
  if (value.includes('\\') || value.includes('://') || value.includes('@')) return false;
  if (/\s/.test(value)) return false;
  for (const char of value) {
    const code = char.charCodeAt(0);
    if (code < 0x20 || code === 0x7f) return false;
  }
  if (value.includes('?') || value.includes('#')) return false;
  const segments = value.split('/');
  for (const segment of segments) {
    if (segment === '..' || segment === '.') return false;
    let decoded = segment;
    try {
      decoded = decodeURIComponent(segment);
    } catch {
      return false;
    }
    if (decoded === '..' || decoded === '.' || decoded.includes('/') || decoded.includes('\\')) return false;
  }
  return true;
}

function fail(code: ConfigErrorCode, message: string): ValidationFailure {
  return { ok: false, code, message };
}

export function validateRuntimeConfig(raw: unknown, manifest: EntryManifest): ValidationResult {
  if (raw === undefined || raw === null || (isPlainObject(raw) && Object.keys(raw).length === 0)) {
    return fail('CONFIG_MISSING', '缺少运行配置');
  }
  if (!isPlainObject(raw)) return fail('CONFIG_INVALID', '运行配置必须是 JSON 对象');

  const credential = findCredentialField(raw);
  if (credential) return fail('CONFIG_CREDENTIAL_FIELD', `运行配置禁止包含凭据字段：${credential}`);

  for (const key of Object.keys(raw)) {
    if (!(RUNTIME_CONFIG_KEYS as readonly string[]).includes(key)) {
      return fail('CONFIG_UNKNOWN_KEY', `运行配置包含未知键：${key}`);
    }
  }
  for (const key of RUNTIME_CONFIG_KEYS) {
    if (!Object.prototype.hasOwnProperty.call(raw, key) || raw[key] === undefined || raw[key] === null) {
      return fail('CONFIG_MISSING', `缺少必填配置项：${key}`);
    }
  }

  if (raw.schemaVersion !== RUNTIME_CONFIG_SCHEMA_VERSION) {
    return fail('CONFIG_VERSION_UNSUPPORTED', `不支持的配置版本：${String(raw.schemaVersion)}`);
  }
  if (typeof raw.appId !== 'string' || !APP_ID.test(raw.appId)) {
    return fail('CONFIG_INVALID', 'appId 格式无效');
  }
  const rule = entryRule(manifest, raw.appId);
  if (!rule) return fail('CONFIG_APP_NOT_ALLOWED', `应用未在入口清单登记：${raw.appId}`);

  if (typeof raw.configVersion !== 'string' || !CONFIG_VERSION.test(raw.configVersion)) {
    return fail('CONFIG_INVALID', 'configVersion 格式无效');
  }
  if (!isSafeSitePath(raw.apiBase)) return fail('CONFIG_PATH_INVALID', 'apiBase 必须是同源站内相对路径');
  if (!rule.apiBasePaths.map(normalizeSitePath).includes(normalizeSitePath(raw.apiBase))) {
    return fail('CONFIG_PATH_NOT_ALLOWED', `apiBase 不在入口清单允许范围内：${raw.apiBase}`);
  }
  if (!isSafeSitePath(raw.loginPath)) return fail('CONFIG_PATH_INVALID', 'loginPath 必须是同源站内相对路径');
  if (!rule.loginPaths.map(normalizeSitePath).includes(normalizeSitePath(raw.loginPath))) {
    return fail('CONFIG_PATH_NOT_ALLOWED', `loginPath 不在入口清单允许范围内：${raw.loginPath}`);
  }
  if (!isPlainObject(raw.featureFlags)) return fail('CONFIG_FLAG_INVALID', 'featureFlags 必须是对象');

  const flags: Record<string, boolean> = {};
  for (const [flag, value] of Object.entries(raw.featureFlags)) {
    if (!rule.featureFlags.includes(flag)) {
      return fail('CONFIG_FLAG_NOT_ALLOWED', `featureFlags 包含未登记开关：${flag}`);
    }
    if (typeof value !== 'boolean') return fail('CONFIG_FLAG_INVALID', `featureFlags.${flag} 必须是布尔值`);
    flags[flag] = value;
  }

  return {
    ok: true,
    config: {
      schemaVersion: RUNTIME_CONFIG_SCHEMA_VERSION,
      appId: raw.appId,
      configVersion: raw.configVersion,
      apiBase: normalizeSitePath(raw.apiBase),
      loginPath: normalizeSitePath(raw.loginPath),
      featureFlags: Object.freeze(flags),
    },
  };
}

function canonicalize(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonicalize);
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    const sorted: Record<string, unknown> = {};
    for (const key of Object.keys(record).sort()) sorted[key] = canonicalize(record[key]);
    return sorted;
  }
  return value;
}

export function canonicalConfig(config: RuntimeConfig): string {
  return JSON.stringify(canonicalize(config));
}

export async function digestRuntimeConfig(config: RuntimeConfig): Promise<string> {
  const bytes = new TextEncoder().encode(canonicalConfig(config));
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) throw new Error('Web Crypto 不可用');
  const digest = await subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
}