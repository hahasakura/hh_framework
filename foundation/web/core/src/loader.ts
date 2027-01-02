import { DEFAULT_ENTRY_MANIFEST, type EntryManifest } from './entry-manifest';
import {
  digestRuntimeConfig,
  isSafeSitePath,
  validateRuntimeConfig,
  type ConfigErrorCode,
  type RuntimeConfig,
} from './runtime-config';

export const RUNTIME_CONFIG_PATH = '/runtime-config.json';

export function makeRequestId(): string {
  const randomUUID = globalThis.crypto?.randomUUID;
  if (typeof randomUUID === 'function') return `cfg-${randomUUID.call(globalThis.crypto)}`;
  return `cfg-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export interface LoadedRuntimeConfig {
  ok: true;
  config: RuntimeConfig;
  digest: string;
  requestId: string;
}

export interface FailedRuntimeConfig {
  ok: false;
  code: ConfigErrorCode;
  message: string;
  requestId: string;
}

export type LoadRuntimeConfigResult = LoadedRuntimeConfig | FailedRuntimeConfig;

export interface LoadRuntimeConfigOptions {
  fetchImpl?: typeof fetch;
  manifest?: EntryManifest;
  configPath?: string;
  requestId?: string;
  timeoutMs?: number;
}

function failure(code: ConfigErrorCode, message: string, requestId: string): FailedRuntimeConfig {
  return { ok: false, code, message, requestId };
}

/**
 * External public runtime config loader. Fetches before app/auth mount, omits
 * credentials, stays same-origin, and validates against the controlled manifest.
 */
export async function loadRuntimeConfig(options: LoadRuntimeConfigOptions = {}): Promise<LoadRuntimeConfigResult> {
  const requestId = options.requestId ?? makeRequestId();
  const configPath = options.configPath ?? RUNTIME_CONFIG_PATH;
  if (!isSafeSitePath(configPath) || configPath !== RUNTIME_CONFIG_PATH) {
    return failure('CONFIG_PATH_INVALID', '运行配置路径必须是同源公开配置路径', requestId);
  }
  const fetchImpl = options.fetchImpl ?? (typeof fetch === 'function' ? fetch.bind(globalThis) : undefined);
  if (!fetchImpl) return failure('CONFIG_UNAVAILABLE', '当前环境无法加载运行配置', requestId);

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs ?? 5000);
  let response: Response;
  try {
    response = await fetchImpl(configPath, {
      method: 'GET',
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
  } catch {
    clearTimeout(timeout);
    return failure('CONFIG_UNAVAILABLE', '无法加载运行配置，请稍后重试', requestId);
  }
  const responseRequestId = response.headers?.get?.('X-Request-Id') || requestId;
  try {
    if (response.status === 404 || response.status === 204) {
      return failure('CONFIG_MISSING', '缺少运行配置', responseRequestId);
    }
    if (!response.ok) {
      return failure('CONFIG_REQUEST_FAILED', `运行配置请求失败（${response.status}）`, responseRequestId);
    }
    let text: string;
    try {
      text = await response.text();
    } catch {
      // 读取响应流失败（连接中断或超时中止）时返回结构化错误，避免调用方收到未处理拒绝
      return failure('CONFIG_REQUEST_FAILED', '运行配置读取失败，请稍后重试', responseRequestId);
    }
    if (!text.trim()) return failure('CONFIG_MISSING', '缺少运行配置', responseRequestId);
    let raw: unknown;
    try {
      raw = JSON.parse(text);
    } catch {
      return failure('CONFIG_INVALID', '运行配置不是有效 JSON', responseRequestId);
    }
    const validated = validateRuntimeConfig(raw, options.manifest ?? DEFAULT_ENTRY_MANIFEST);
    if (!validated.ok) return { ...validated, requestId: responseRequestId };
    const digest = await digestRuntimeConfig(validated.config);
    return { ok: true, config: validated.config, digest, requestId: responseRequestId };
  } finally {
    clearTimeout(timeout);
  }
}