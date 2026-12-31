import React, { useState } from 'react';
import { Button } from 'antd';
import {
  UPLOAD_EMPTY_MESSAGE,
  UPLOAD_INTERRUPTED_MESSAGE,
  normalizeError,
  type FileView,
} from './formModel';
import './components.css';

export interface HHUploadProps {
  files: FileView[];
  disabled?: boolean;
  onSelect: (file: File) => void;
  onRetry: (id: string) => void;
}

/**
 * 上传控件（CMP-011）：仅通过同源回调提交本地文件，不直连对象存储；
 * 展示进行中、中断、失败与完成状态，中断/失败可重试，禁用时不触发任何回调。
 */
export default function HHUpload({ files, disabled = false, onSelect, onRetry }: HHUploadProps) {
  const [selectedName, setSelectedName] = useState('');

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    if (disabled) return;
    const file = event.target.files?.[0];
    if (!file) return;
    setSelectedName(file.name);
    onSelect(file);
    event.target.value = '';
  };

  return (
    <section className="hh-upload" aria-label="文件上传">
      <div className="hh-upload-picker">
        <label className="hh-upload-label" htmlFor="hh-upload-input">
          选择文件
        </label>
        <input
          id="hh-upload-input"
          className="hh-upload-input"
          type="file"
          aria-label="选择文件"
          disabled={disabled}
          onChange={handleFileChange}
        />
        {selectedName ? <span className="hh-upload-selected">已选择：{selectedName}</span> : null}
      </div>

      {files.length === 0 ? (
        <p className="hh-empty" role="status">{UPLOAD_EMPTY_MESSAGE}</p>
      ) : (
        <ul className="hh-upload-list" aria-label="上传文件列表">
          {files.map((file) => {
            const progress = Math.max(0, Math.min(100, Math.round(file.progress ?? 0)));
            const retryable = file.status === 'interrupted' || file.status === 'failed';
            return (
              <li key={file.id} className={`hh-upload-item hh-upload-${file.status}`} data-file-id={file.id}>
                <div className="hh-upload-info">
                  <span className="hh-upload-name">{file.name || '未命名文件'}</span>
                  <span className="hh-upload-status">
                    {file.status === 'uploading'
                      ? `上传中 ${progress}%`
                      : file.status === 'interrupted'
                        ? UPLOAD_INTERRUPTED_MESSAGE
                        : file.status === 'failed'
                          ? `上传失败：${normalizeError(file.error ?? '请联系管理员重试')}`
                          : file.status === 'done'
                            ? '已完成'
                            : '等待上传'}
                  </span>
                </div>
                {file.status === 'uploading' ? (
                  <div
                    className="hh-upload-progress"
                    role="progressbar"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={progress}
                    aria-label={`${file.name} 上传进度`}
                  >
                    <span style={{ width: `${progress}%` }} />
                  </div>
                ) : null}
                {retryable ? (
                  <Button className="hh-btn" onClick={() => !disabled && onRetry(file.id)} disabled={disabled}>
                    重试
                  </Button>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
