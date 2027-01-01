/**
 * S04 文件生命周期与管理页（PAGE-015 /files）：
 * 展示租户配额、文件摘要、引用计数与清理预览；上传经 HHUpload 同源提交，
 * 绑定/解除引用与清理预览只发送命令，不直接操作对象存储，删除必须由服务端在非预览模式裁决。
 */
import React, { useMemo, useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHStatus from '../../../foundation/web/components/HHStatus';
import HHUpload from '../../../foundation/web/components/HHUpload';
import type { FileView } from '../../../foundation/web/components/formModel';

export type FilesMode = 'LIST' | 'PREVIEW';

export interface FileSummaryView {
  objectId: string;
  filename: string;
  mime: string;
  bytes: number;
  sha256: string;
  version: number;
  activeReferences: number;
  expiresAt: string;
  uploadStatus?: 'uploading' | 'done' | 'failed';
}

export interface FileReferenceView {
  refId: string;
  objectId: string;
  ownerRef: string;
  purpose: string;
  active: boolean;
  version: number;
}

export interface CleanupCandidateView {
  objectId: string;
  filename: string;
  sha256: string;
  bytes: number;
  expiresAt: string;
  activeReferences: number;
}

export interface QuotaUsageView {
  used: number;
  reserved: number;
  quota: number;
}

export interface FilesPageProps {
  mode?: FilesMode;
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  errorText?: string;
  tenantId?: string;
  files?: readonly FileSummaryView[];
  references?: readonly FileReferenceView[];
  cleanupCandidates?: readonly CleanupCandidateView[];
  quota?: QuotaUsageView;
  uploads?: readonly FileView[];
  onRetry?: () => void;
  onRefresh?: () => void;
  onSelectFile?: (file: File) => void;
  onRetryUpload?: (id: string) => void;
  onBindReference?: (objectId: string, ownerRef: string, purpose: string, expectedVersion: number) => void | Promise<void>;
  onUnbindReference?: (refId: string, expectedVersion: number) => void | Promise<void>;
  onPreviewCleanup?: () => void | Promise<void>;
}

function percent(part: number, total: number): string {
  if (!Number.isFinite(part) || !Number.isFinite(total) || total <= 0) return '0%';
  return `${Math.min(100, Math.max(0, Math.round((part / total) * 100)))}%`;
}

/** 页面仅保留本地筛选和非敏感表单草稿，不把令牌或下载直链写入 URL。 */
export default function FilesPage({
  mode = 'LIST',
  phase = 'ready',
  requestId,
  errorText,
  tenantId = '',
  files = [],
  references = [],
  cleanupCandidates = [],
  quota = { used: 0, reserved: 0, quota: 0 },
  uploads = [],
  onRetry,
  onRefresh,
  onSelectFile,
  onRetryUpload,
  onBindReference,
  onUnbindReference,
  onPreviewCleanup,
}: FilesPageProps) {
  const [query, setQuery] = useState('');
  const [ownerRef, setOwnerRef] = useState('');
  const [purpose, setPurpose] = useState('attachment');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const visibleFiles = useMemo(() => {
    const text = query.trim().toLowerCase();
    return files.filter((item) =>
      !text || item.filename.toLowerCase().includes(text) || item.objectId.toLowerCase().includes(text));
  }, [files, query]);

  if (phase !== 'ready') {
    return (
      <main className="hh-files" aria-label="文件与引用">
        <HHStatus phase={phase} requestId={requestId} errorText={errorText} onRetry={onRetry} />
      </main>
    );
  }

  const run = async (task: () => void | Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await task();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '操作失败，请核对版本后重试');
    } finally {
      setBusy(false);
    }
  };

  const bind = (file: FileSummaryView) => {
    const owner = ownerRef.trim();
    if (!owner || !purpose.trim()) {
      setError('绑定引用必须填写所属对象与用途');
      return;
    }
    return run(() => onBindReference?.(file.objectId, owner, purpose.trim(), file.version));
  };

  return (
    <main className="hh-files" aria-label="文件与引用">
      <header>
        <h1>文件与引用</h1>
        <p>租户：{tenantId || '当前租户'}；文件按引用授权，解除引用后旧地址失效，清理仅先预览。</p>
        <Space wrap>
          <Tag>已用 {quota.used} 字节</Tag>
          <Tag>预占 {quota.reserved} 字节</Tag>
          <Tag>配额 {quota.quota} 字节</Tag>
          <Tag color="blue">使用率 {percent(quota.used + quota.reserved, quota.quota)}</Tag>
        </Space>
        <Space wrap>
          <Button onClick={() => onRefresh?.()} disabled={busy}>刷新</Button>
          <Button onClick={() => onPreviewCleanup?.()} disabled={busy}>清理预览</Button>
        </Space>
      </header>

      <section aria-label="上传文件">
        <h2>上传文件</h2>
        <p>上传先进入暂存并预占配额，确认后返回 SHA-256 摘要与版本；类型或大小超限会被拒绝。</p>
        <HHUpload
          files={uploads as FileView[]}
          disabled={busy}
          onSelect={(file) => onSelectFile?.(file)}
          onRetry={(id) => onRetryUpload?.(id)}
        />
      </section>

      {error ? <p role="alert" className="hh-field-error">{error}</p> : null}

      {mode === 'PREVIEW' ? (
        <section aria-label="清理预览">
          <h2>清理预览</h2>
          <p role="status">仅展示到期且无有效引用的候选文件，不会在此页执行删除。</p>
          {cleanupCandidates.length === 0 ? (
            <HHStatus phase="empty" emptyText="暂无到期且无有效引用的清理候选" />
          ) : (
            <ul>
              {cleanupCandidates.map((item) => (
                <li key={item.objectId}>
                  {item.filename}（{item.objectId}）；摘要：{item.sha256 ?? '—'}；大小：{item.bytes} 字节；
                  到期：{item.expiresAt}；有效引用：{item.activeReferences}
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : (
        <section aria-label="文件列表">
          <h2>文件列表</h2>
          <label>
            搜索文件
            <input aria-label="搜索文件" value={query} onChange={(event) => setQuery(event.target.value)} />
          </label>
          <label>
            绑定所属对象
            <input aria-label="绑定所属对象" value={ownerRef} onChange={(event) => setOwnerRef(event.target.value)} maxLength={120} />
          </label>
          <label>
            引用用途
            <input aria-label="引用用途" value={purpose} onChange={(event) => setPurpose(event.target.value)} maxLength={80} />
          </label>
          {visibleFiles.length === 0 ? (
            <HHStatus phase="empty" emptyText="暂无文件，请先上传并确认" />
          ) : (
            <ul>
              {visibleFiles.map((file) => (
                <li key={file.objectId}>
                  <article>
                    <h3>{file.filename}</h3>
                    <p>
                      对象：{file.objectId}；MIME：{file.mime}；大小：{file.bytes} 字节；
                      <Tag>版本 {file.version}</Tag>；有效引用 {file.activeReferences}；
                      到期：{file.expiresAt}
                    </p>
                    <p>SHA-256：{file.sha256}</p>
                    <Space wrap>
                      <Button onClick={() => bind(file)} disabled={busy || file.uploadStatus === 'failed'}>
                        绑定引用
                      </Button>
                    </Space>
                  </article>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <section aria-label="引用列表">
        <h2>引用列表</h2>
        {references.length === 0 ? (
          <HHStatus phase="empty" emptyText="暂无引用记录" />
        ) : (
          <ul>
            {references.map((ref) => (
              <li key={ref.refId}>
                {ref.refId} → {ref.objectId}；所属：{ref.ownerRef}；用途：{ref.purpose}；
                <Tag color={ref.active ? 'green' : 'default'}>{ref.active ? '有效' : '已解除'}</Tag>
                <Tag>版本 {ref.version}</Tag>
                {ref.active ? (
                  <Button
                    onClick={() => run(() => onUnbindReference?.(ref.refId, ref.version))}
                    disabled={busy}
                  >
                    解除引用
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
