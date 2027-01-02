/**
 * TASK-R04 Web 接入包 React 入口（PAGE-026 接入方 A 与 B）。
 * 复用已有 CMP-004 HHLauncher、CMP-007 HHDetail、CMP-011 HHUpload、HHStatus 与 U02 主题令牌，
 * 不依赖管理端私有路由或页面，也不在浏览器复制领域聚合或策略实现。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Button, ConfigProvider } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import HHLauncher from '../shell/HHLauncher';
import type { Entry } from '../shell/shellModel';
import HHDetail from '../templates/HHDetail';
import HHUpload from '../components/HHUpload';
import HHStatus from '../components/HHStatus';
import type { TemplateField } from '../schema/templateSchema';
import { createTheme, type ThemeConfig } from '../theme/theme';
import {
  createPlatformSdk,
  type PlatformSdk,
  type PlatformSdkOptions,
  type PlatformSnapshot,
} from './core';
import './page.css';

export type ConsumerThemeBrand = 'hh-default' | 'hh-purple';

export interface ConsumerAppOptions extends PlatformSdkOptions {
  /** 接入方展示标识（A/B）。 */
  consumerId: 'A' | 'B' | string;
  /** 公开主题品牌，仅复用 U02 允许的品牌，不新建样式体系。 */
  themeBrand?: ConsumerThemeBrand;
  /** 挂载节点 id；默认 root。 */
  mountId?: string;
  /** 页面标题，默认“接入方 A 与 B”。 */
  title?: string;
}

export interface WebPlatformConsumerProps {
  sdk: PlatformSdk;
  consumerId: string;
  theme: ThemeConfig;
  title?: string;
  /** 登录成功后的跳转执行器；默认 window.location.assign。 */
  navigate?: (url: string) => void;
  /** 测试或宿主提供的当前地址；默认 window.location。 */
  currentUrl?: string;
  onReturn?: () => void;
}

interface DetailRecord {
  id: string;
  name: string;
  status: string;
  objectId: string;
  version: string;
  boundRefId: string;
  purpose: string;
  note: string;
  longText: string;
}

/** CMP-007 详情字段：只读字段全部来自已上传对象与引用结果，未授权字段不进入 DOM。 */
const DETAIL_FIELDS: TemplateField[] = [
  { name: 'name', label: '文件名称', type: 'readonly' },
  { name: 'status', label: '状态', type: 'readonly' },
  { name: 'objectId', label: '对象标识', type: 'readonly' },
  { name: 'version', label: '版本', type: 'readonly' },
  { name: 'boundRefId', label: '引用标识', type: 'readonly' },
  { name: 'purpose', label: '用途', type: 'readonly' },
  { name: 'note', label: '说明', type: 'readonly' },
  { name: 'longText', label: '长文', type: 'readonly' },
];

function cssVariables(theme: ThemeConfig): React.CSSProperties {
  const vars: Record<string, string> = {
    '--hh-color-primary': theme.tokens.colors.colorPrimary,
    '--hh-color-ink': theme.tokens.colors.colorText,
    '--hh-color-text': theme.tokens.colors.colorText,
    '--hh-color-panel': theme.tokens.colors.colorBg,
    '--hh-color-border': theme.tokens.colors.colorBorder,
    '--hh-color-danger': theme.tokens.colors.colorError,
    '--hh-color-success': theme.tokens.colors.colorSuccess,
    '--hh-color-warning': theme.tokens.colors.colorWarning,
    '--hh-px-body': theme.tokens.fontSize.fontSizeBase,
    '--hh-px-note': theme.tokens.fontSize.fontSizeSM,
    '--hh-px-label': theme.tokens.fontSize.fontSizeBase,
    '--hh-px-title': theme.tokens.fontSize.fontSizeXL,
    '--hh-px-compact': theme.tokens.spacing.spaceSM,
    '--hh-px-space': theme.tokens.spacing.spaceXS,
    '--hh-px-corner': theme.tokens.radius.radiusMD,
    '--hh-px-radius': theme.tokens.radius.radiusLG,
    '--hh-px-panel': theme.tokens.spacing.spaceMD,
    '--hh-px-page': theme.tokens.spacing.spaceLG,
    '--hh-px-heading': theme.tokens.fontSize.fontSizeLG,
  };
  return vars as React.CSSProperties;
}

/** 将公开入口 DTO 映射到 CMP-004 已登记公共路由 /open 的展示项，不引入任何管理端私有页面。 */
function toLauncherEntries(entries: PlatformSnapshot['entries']): Entry[] {
  return entries.map((entry) => ({
    id: entry.entryId,
    appId: entry.appId,
    kind: 'admin' as const,
    title: entry.name || entry.entryId,
    path: '/open',
    menuPrefix: 'open',
    menus: [],
  }));
}

function errorTextOf(snapshot: PlatformSnapshot, fallback: string): string {
  const error = snapshot.error;
  return error ? `${fallback}：${error.message}` : fallback;
}

export function WebPlatformConsumer({
  sdk,
  consumerId,
  theme,
  title = '接入方 A 与 B',
  navigate,
  currentUrl,
  onReturn,
}: WebPlatformConsumerProps) {
  const [snapshot, setSnapshot] = useState<PlatformSnapshot>(() => sdk.getSnapshot());
  const [detail, setDetail] = useState<DetailRecord | null>(null);
  const blobsRef = useRef(new Map<string, File>());
  const uploadKeySeq = useRef(0);
  const bootstrapRef = useRef(false);

  useEffect(() => {
    const unsubscribe = sdk.subscribe(setSnapshot);
    setSnapshot(sdk.getSnapshot());
    return unsubscribe;
  }, [sdk]);

  const activeEntryId = snapshot.activeEntry?.entryId ?? '';

  // 切换入口时丢弃旧文件详情与待重试文件，避免跨入口残留
  useEffect(() => {
    setDetail(null);
    blobsRef.current.clear();
  }, [activeEntryId]);

  // 会话退出、过期、失权或配置失败时清理本地详情与文件引用，防止敏感内容继续展示
  useEffect(() => {
    if (
      snapshot.phase === 'expired' ||
      snapshot.phase === 'denied' ||
      snapshot.phase === 'anonymous' ||
      snapshot.phase === 'config-error'
    ) {
      setDetail(null);
      blobsRef.current.clear();
    }
  }, [snapshot.phase]);

  useEffect(() => {
    if (bootstrapRef.current) return;
    bootstrapRef.current = true;
    const search = currentUrl ?? (typeof window !== 'undefined' ? window.location.search : '');
    const shouldResume = search.includes('sso=ok');
    void (async () => {
      const configResult = await sdk.loadRuntimeConfig();
      if (configResult.status !== 'ok' || !shouldResume) return;
      const sessionResult = await sdk.loadSession();
      if (sessionResult.status !== 'ok') return;
      const entriesResult = await sdk.loadEntries();
      if (entriesResult.status === 'ok' && entriesResult.data && entriesResult.data.length > 0) {
        await sdk.enterEntry(entriesResult.data[0]);
      }
    })();
  }, [sdk, currentUrl]);

  const go = (url: string) => {
    if (navigate) navigate(url);
    else if (typeof window !== 'undefined') window.location.assign(url);
  };

  const handleLogin = async () => {
    const result = await sdk.login();
    if (result.status === 'ok' && result.data?.redirect) go(result.data.redirect);
  };

  const handleReturn = () => {
    setDetail(null);
    blobsRef.current.clear();
    sdk.returnToEntry();
    if (onReturn) onReturn();
    else if (typeof window !== 'undefined' && window.location.search) {
      window.history.replaceState({}, '', window.location.pathname);
    }
  };

  const handleSwitchPool = async () => {
    const result = await sdk.switchPool('Q');
    if (result.status === 'ok' && result.data?.redirect) go(result.data.redirect);
  };

  const handleEntryChoose = (entryId: string) => {
    const entry = snapshot.entries.find((item) => item.entryId === entryId);
    if (entry) {
      setDetail(null);
      blobsRef.current.clear();
      void sdk.enterEntry(entry);
    }
  };

  const handleSelectFile = (file: File) => {
    const entryId = snapshot.activeEntry?.entryId ?? 'entry';
    uploadKeySeq.current += 1;
    // 幂等键带上选择序号，避免同名同大小文件连续上传复用旧幂等键
    const key = `upload-${snapshot.appId}-${entryId}-${file.name}-${file.size}-${file.lastModified}-${uploadKeySeq.current}`;
    blobsRef.current.set(key, file);
    void sdk.uploadFile({ name: file.name, size: file.size, type: file.type, blob: file }, { idempotencyKey: key });
  };

  const handleRetryFile = (fileId: string) => {
    const entry = snapshot.files.find((item) => item.id === fileId || `file-${item.idempotencyKey}` === fileId);
    if (!entry) return;
    const key = entry.idempotencyKey ?? '';
    const blob = blobsRef.current.get(key);
    if (!blob) return;
    void sdk.uploadFile({ name: blob.name, size: blob.size, type: blob.type, blob }, { idempotencyKey: key });
  };

  const latestFile = useMemo(() => {
    const done = snapshot.files.filter((file) => file.objectId);
    return done.length > 0 ? done[done.length - 1] : null;
  }, [snapshot.files]);

  const launcherItems = useMemo(() => toLauncherEntries(snapshot.entries), [snapshot.entries]);
  const canUpload = sdk.authorizeAction('file.upload').allowed;
  const canManage = sdk.authorizeAction('file.manage').allowed;
  const canDownload = sdk.authorizeAction('file.download').allowed;
  const busy = snapshot.busy || snapshot.phase === 'loading' || snapshot.phase === 'session-loading' || snapshot.phase === 'config-loading';
  const themeBrandId = theme.brand.id;

  const openFileDetail = () => {
    if (!latestFile) return;
    setDetail({
      id: `detail-${latestFile.id}`,
      name: latestFile.name,
      status: latestFile.status === 'done' ? '已完成' : latestFile.status,
      objectId: latestFile.objectId ?? '—',
      version: latestFile.version !== undefined ? String(latestFile.version) : '—',
      boundRefId: snapshot.reference?.refId ?? '—',
      purpose: snapshot.reference?.purpose ?? 'view',
      note: snapshot.reference?.bound ? '已绑定引用，可下载' : '尚未绑定引用',
      longText: '这是一段用于验证长文换行与窄屏无横向溢出的合成说明：接入包只消费公开 DTO，不复制领域聚合或策略实现，金额、租户与成员上下文仅驻留标签页内存。',
    });
  };

  const content = (() => {
    if (snapshot.phase === 'config-loading') {
      return <HHStatus phase="loading" />;
    }
    if (snapshot.phase === 'config-error') {
      return (
        <div className="hh-consumer-state" data-testid="config-error-state">
          <HHStatus
            phase="error"
            requestId={snapshot.configError?.requestId}
            errorText={`运行配置加载失败：${snapshot.configError?.message ?? '配置不可用'}`}
            onRetry={() => void sdk.loadRuntimeConfig()}
          />
        </div>
      );
    }
    if (snapshot.phase === 'anonymous') {
      return (
        <div className="hh-consumer-state" data-testid="anonymous-state">
          <p className="hh-consumer-state-text">登录态：未登录（匿名仅可发起登录跳转）</p>
          {snapshot.error ? (
            <HHStatus
              phase="error"
              requestId={snapshot.error.requestId || snapshot.requestId}
              errorText={errorTextOf(snapshot, '登录失败')}
              onRetry={() => void handleLogin()}
            />
          ) : null}
        </div>
      );
    }
    if (snapshot.phase === 'expired') {
      return (
        <div className="hh-consumer-state" data-testid="expired-state">
          <div className="hh-consumer-alert" role="alert">
            <span>会话已过期，请重新登录。{snapshot.error?.message ? `（${snapshot.error.message}）` : ''}</span>
            {snapshot.error?.requestId || snapshot.requestId ? (
              <span className="hh-consumer-request" data-testid="expired-request-id">请求编号：{snapshot.error?.requestId || snapshot.requestId}</span>
            ) : null}
          </div>
          <div className="hh-consumer-inline-actions">
            <Button data-testid="relogin-button" onClick={() => void (async () => { handleReturn(); await handleLogin(); })()}>
              重新登录
            </Button>
            <Button data-testid="return-button" onClick={handleReturn}>返回</Button>
          </div>
        </div>
      );
    }
    if (snapshot.phase === 'denied') {
      return (
        <div className="hh-consumer-state" data-testid="denied-state">
          <HHStatus
            phase="unauthorized"
            requestId={snapshot.error?.requestId || snapshot.requestId}
          />
          <div className="hh-consumer-inline-actions">
            <Button data-testid="return-button" onClick={handleReturn}>返回</Button>
          </div>
        </div>
      );
    }
    if (snapshot.phase === 'empty') {
      return (
        <div className="hh-consumer-state" data-testid="empty-state">
          <HHStatus
            phase="empty"
            emptyText="暂无接入方 A 与 B数据"
            onRetry={handleReturn}
          />
        </div>
      );
    }
    if (snapshot.phase === 'error') {
      return (
        <div className="hh-consumer-state" data-testid="error-state">
          <HHStatus
            phase="error"
            requestId={snapshot.error?.requestId || snapshot.requestId}
            errorText={errorTextOf(snapshot, '加载失败')}
            onRetry={() => void sdk.reload()}
          />
          <div className="hh-consumer-inline-actions">
            <Button data-testid="return-button" onClick={handleReturn}>返回</Button>
          </div>
        </div>
      );
    }
    if (snapshot.phase === 'session-loading' || snapshot.phase === 'loading' || snapshot.phase === 'need-entry') {
      if (snapshot.phase === 'need-entry' && snapshot.entries.length > 0) {
        // 入口已返回但尚未进入上下文时，展示入口切换与继续读取动作
      } else {
        return (
          <div className="hh-consumer-state" data-testid="loading-state">
            {snapshot.session ? (
              <p className="hh-consumer-field" data-testid="login-state">
                登录态：已登录 · 池 {snapshot.session.poolId} · 用户 {snapshot.session.userId}
              </p>
            ) : null}
            <HHStatus phase="loading" />
          </div>
        );
      }
    }

    const sessionLine = snapshot.session
      ? `登录态：已登录 · 池 ${snapshot.session.poolId} · 用户 ${snapshot.session.userId} · 到期 ${snapshot.session.expiresAt}`
      : '登录态：未登录';
    return (
      <div className="hh-consumer-content" data-testid="ready-content">
        <section className="hh-consumer-section" aria-label="登录态">
          <h2 className="hh-consumer-section-title">登录态</h2>
          <p className="hh-consumer-field" data-testid="login-state">{sessionLine}</p>
          {snapshot.error ? (
            <HHStatus
              phase="error"
              requestId={snapshot.error.requestId || snapshot.requestId}
              errorText={errorTextOf(snapshot, '请求失败')}
              onRetry={() => void sdk.reload()}
            />
          ) : null}
        </section>

        <section className="hh-consumer-section" aria-label="入口">
          <h2 className="hh-consumer-section-title">入口</h2>
          <div className="hh-consumer-entry-row" data-testid="entry-field">
            {snapshot.activeEntry && snapshot.context ? (
              <span className="hh-consumer-field" data-testid="entry-active">
                当前入口：{snapshot.activeEntry.entryId}（{snapshot.activeEntry.name}） · 租户 {snapshot.activeEntry.tenantId} · 成员 {snapshot.activeEntry.memberId} · 上下文版本 rev {snapshot.context.revision}
              </span>
            ) : (
              <span className="hh-consumer-field">尚未选择入口</span>
            )}
            {launcherItems.length > 0 ? (
              <HHLauncher
                items={launcherItems}
                active={snapshot.activeEntry?.entryId}
                onChoose={handleEntryChoose}
                onClose={() => undefined}
              />
            ) : null}
          </div>
        </section>

        <section className="hh-consumer-section" aria-label="字典">
          <h2 className="hh-consumer-section-title">字典（共 {snapshot.dictionaryTotal} 条）</h2>
          {snapshot.dictionary.length === 0 ? (
            <HHStatus phase="empty" emptyText="暂无字典条目" />
          ) : (
            <ul className="hh-consumer-dict-list" aria-label="字典条目">
              {snapshot.dictionary.map((item) => (
                <li
                  key={`${item.kind}-${item.code}`}
                  className={`hh-consumer-dict-item${item.kind === 'notice' ? ' hh-consumer-long' : ''}`}
                  data-testid="dict-item"
                  data-code={item.code}
                  data-kind={item.kind}
                >
                  <span className="hh-consumer-dict-code">{item.code}</span>
                  <span className="hh-consumer-dict-kind">{item.kind}</span>
                  <span className="hh-consumer-dict-label">{item.label}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="hh-consumer-section" aria-label="附件动作">
          <h2 className="hh-consumer-section-title">附件动作</h2>
          <div className="hh-consumer-upload-wrap" data-testid="upload-section">
            <HHUpload
              files={snapshot.files}
              disabled={busy || !canUpload}
              onSelect={handleSelectFile}
              onRetry={handleRetryFile}
            />
          </div>
          {latestFile ? (
            <p className="hh-consumer-field" data-testid="upload-result">
              上传结果：{latestFile.objectId} · 版本 {latestFile.version} · 状态 {latestFile.status}
            </p>
          ) : null}
          <div className="hh-consumer-inline-actions">
            <Button
              data-testid="bind-button"
              disabled={busy || !latestFile || !canManage || !latestFile.objectId}
              onClick={() => {
                if (!latestFile?.objectId) return;
                void sdk.bindReference({
                  objectId: latestFile.objectId,
                  ownerRef: 'demo-owner',
                  purpose: 'view',
                  expectedVersion: latestFile.version ?? 1,
                  idempotencyKey: `bind-${snapshot.appId}-${latestFile.objectId}-${latestFile.version ?? 1}`,
                });
              }}
            >
              绑定引用
            </Button>
            <Button
              data-testid="download-button"
              disabled={busy || !snapshot.reference?.bound || !canDownload}
              onClick={() => {
                if (!snapshot.reference?.bound) return;
                void sdk.downloadReference({ refId: snapshot.reference.refId, purpose: snapshot.reference.purpose });
              }}
            >
              下载附件
            </Button>
            <Button
              data-testid="unbind-button"
              disabled={busy || !snapshot.reference?.bound || !canManage}
              onClick={() => {
                if (!snapshot.reference?.bound || !latestFile?.objectId) return;
                void sdk.unbindReference({
                  objectId: snapshot.reference.objectId,
                  ownerRef: snapshot.reference.ownerRef,
                  purpose: snapshot.reference.purpose,
                  expectedVersion: snapshot.reference.version,
                  refId: snapshot.reference.refId,
                  idempotencyKey: `unbind-${snapshot.appId}-${snapshot.reference.refId}-${snapshot.reference.version}`,
                });
              }}
            >
              解除引用
            </Button>
            <Button data-testid="detail-open" disabled={!latestFile} onClick={openFileDetail}>
              查看附件详情
            </Button>
          </div>
          {snapshot.reference ? (
            <p className="hh-consumer-field" data-testid="reference-info">
              引用：{snapshot.reference.refId} · 版本 {snapshot.reference.version} · {snapshot.reference.bound ? '已绑定' : '已解除'}
            </p>
          ) : null}
          {snapshot.download ? (
            <p className="hh-consumer-field" data-testid="download-result">
              下载文件：{snapshot.download.fileName}（{snapshot.download.size} 字节） · 下载内容：{snapshot.download.text}
            </p>
          ) : null}
          {snapshot.unknownWrite ? (
            <div className="hh-consumer-alert" role="alert" data-testid="unknown-write">
              <span>{snapshot.unknownWrite.message}（请求编号：{snapshot.unknownWrite.requestId}）</span>
              <Button
                data-testid="retry-unknown"
                onClick={() => {
                  const retryTarget = snapshot.files.find((file) => file.status === 'interrupted' || file.status === 'failed');
                  if (retryTarget) handleRetryFile(retryTarget.id);
                }}
              >
                按原请求键重试
              </Button>
            </div>
          ) : null}
        </section>
      </div>
    );
  })();

  const actionDisabled = busy || snapshot.phase === 'config-loading' || snapshot.phase === 'config-error';

  return (
    <div
      className="hh-consumer-root"
      style={cssVariables(theme)}
      data-testid="consumer-root"
      data-consumer={consumerId}
      data-theme={themeBrandId}
      data-config-version={snapshot.configVersion}
      data-app-id={snapshot.appId}
    >
      <main className="hh-consumer-page">
        <section className="hh-consumer-card" aria-label={title}>
          <h1 className="hh-consumer-title" data-testid="page-title">{title}</h1>
          <p className="hh-consumer-subtitle" data-testid="config-summary">
            接入方 {consumerId} · 应用 {snapshot.appId || '—'} · 配置版本 {snapshot.configVersion || '—'} · 主题 {themeBrandId}
          </p>
          <div className="hh-consumer-actions" data-testid="action-area">
            {snapshot.phase === 'anonymous' || snapshot.phase === 'config-loading' ? (
              <Button
                data-testid="login-button"
                type="primary"
                disabled={actionDisabled}
                onClick={() => void handleLogin()}
              >
                登录
              </Button>
            ) : null}
            <Button
              data-testid="logout-button"
              disabled={actionDisabled || !snapshot.session}
              onClick={() => void (async () => { await sdk.logout(); handleReturn(); })()}
            >
              本端退出
            </Button>
            <Button
              data-testid="revoke-button"
              disabled={actionDisabled || !snapshot.session}
              onClick={() => void sdk.revoke('ALL_DEVICES', 'home')}
            >
              扩展退出
            </Button>
            <Button
              data-testid="switch-pool-button"
              disabled={actionDisabled || !snapshot.session}
              onClick={() => void handleSwitchPool()}
            >
              切换池
            </Button>
          </div>
          {snapshot.notice ? <p className="hh-consumer-notice" role="status" data-testid="notice">{snapshot.notice}</p> : null}
          {content}
        </section>
        {detail ? (
          <HHDetail
            item={detail as unknown as Record<string, unknown> & { id: string }}
            fields={DETAIL_FIELDS}
            title="附件详情"
            readOnly
            onClose={() => setDetail(null)}
          />
        ) : null}
      </main>
    </div>
  );
}

/** 将公开主题令牌映射到 ConfigProvider，保持全站组件继承同一主题。 */
export function ConsumerThemeProvider({
  theme,
  children,
}: {
  theme: ThemeConfig;
  children: React.ReactNode;
}) {
  return (
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          colorPrimary: theme.tokens.colors.colorPrimary,
          colorSuccess: theme.tokens.colors.colorSuccess,
          colorWarning: theme.tokens.colors.colorWarning,
          colorError: theme.tokens.colors.colorError,
          colorText: theme.tokens.colors.colorText,
          colorBgBase: theme.tokens.colors.colorBg,
          colorBorder: theme.tokens.colors.colorBorder,
          borderRadius: 6,
        },
      }}
    >
      {children}
    </ConfigProvider>
  );
}

export function mountConsumer(options: ConsumerAppOptions): void {
  const container = document.getElementById(options.mountId ?? 'root');
  if (!container) throw new Error('缺少挂载节点 #root');
  const theme = createTheme(options.themeBrand ?? 'hh-default');
  const sdk = createPlatformSdk(options);
  createRoot(container).render(
    <ConsumerThemeProvider theme={theme}>
      <WebPlatformConsumer
        sdk={sdk}
        consumerId={options.consumerId}
        theme={theme}
        title={options.title ?? '接入方 A 与 B'}
      />
    </ConsumerThemeProvider>,
  );
}
