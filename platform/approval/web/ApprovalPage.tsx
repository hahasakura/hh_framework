import React from 'react';
import './ApprovalWorkbench.css';

export interface ApprovalItem {
  taskId: string;
  title: string;
  status: 'PENDING' | 'APPROVED' | 'REJECTED';
  approver: string;
}

export interface ApprovalWorkbenchProps {
  items: ApprovalItem[];
  messagingEnabled: boolean;
  notice?: string;
  onDecide: (taskId: string, approved: boolean) => void;
}

/** M06 审批工作台：消息模块关闭时审批仍可独立完成，开启后展示待办与结果通知入口。 */
export default function ApprovalWorkbenchPage(props: ApprovalWorkbenchProps) {
  return (
    <main className="hh-approval-workbench" aria-label="审批工作台">
      <header>
        <h1>审批工作台</h1>
        <span className="hh-approval-channel">消息通知：{props.messagingEnabled ? '已启用' : '未启用（审批可独立完成）'}</span>
      </header>
      {props.notice ? <div className="hh-approval-notice" role="status">{props.notice}</div> : null}
      {props.items.length === 0 ? (
        <div className="hh-approval-empty" role="status">暂无待办</div>
      ) : (
        <ul className="hh-approval-list">
          {props.items.map((item) => (
            <li key={item.taskId}>
              <span>{item.title}</span>
              <span>{item.approver}</span>
              <span>{item.status}</span>
              {item.status === 'PENDING' ? (
                <span className="hh-approval-actions">
                  <button type="button" onClick={() => props.onDecide(item.taskId, true)}>通过</button>
                  <button type="button" onClick={() => props.onDecide(item.taskId, false)}>驳回</button>
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
