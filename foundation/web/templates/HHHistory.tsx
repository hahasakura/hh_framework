/**
 * HHHistory（CMP-012）：只读历史时间线模板。
 * 按服务端 seq 排序（reverse 控制升降序），节点 12、行距 20；
 * 不提供编辑/删除入口，仅通过 onInspect 查看指定记录。
 */
import React, { useMemo } from 'react';
import HHStatus from '../components/HHStatus';
import { normalizeError } from '../components/formModel';
import { historyEmptyMessage, sortHistory, type HistoryItem } from '../schema/templateSchema';
import './template.css';

export interface HHHistoryProps {
  events: HistoryItem[];
  reverse?: boolean;
  onInspect: (id: string) => void;
  title?: string;
}

export default function HHHistory({ events = [], reverse = false, onInspect, title = '历史记录' }: HHHistoryProps) {
  const sorted = useMemo(() => sortHistory(events, reverse), [events, reverse]);
  return (
    <section className="hh-template hh-history" aria-label={title}>
      <h3 className="hh-history-title">{title}</h3>
      {sorted.length === 0 ? (
        <HHStatus phase="empty" emptyText={historyEmptyMessage()} />
      ) : (
        <ol className="hh-history-list" aria-label="历史记录">
          {sorted.map((item) => (
            <li key={item.id} className="hh-history-item" data-seq={item.seq}>
              <span className="hh-history-dot" aria-hidden="true" />
              <div className="hh-history-main">
                <span className="hh-history-seq">#{item.seq}</span>
                <span className="hh-history-label" data-word-wrap="anywhere">{normalizeError(item.label) || '未命名记录'}</span>
                <time className="hh-history-at">{item.at}</time>
              </div>
              <button
                type="button"
                className="hh-history-inspect hh-btn"
                aria-label={`查看 #${item.seq} ${item.label}`}
                onClick={() => onInspect(item.id)}
              >
                查看
              </button>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
