import React, { useState } from 'react';
import { Button } from 'antd';
import { checkRecordAction } from './model';

export interface HHActionGateProps {
  /** 记录级动作标识，例如 document.archive。 */
  actionId: string;
  /** 服务端下发的有效动作。 */
  grantedActions: readonly string[];
  onAction: () => void;
  /** 当前标签页上下文是否仍有效；过期时拒绝并提示刷新。 */
  recordContextValid?: boolean;
  disabled?: boolean;
  children?: React.ReactNode;
}

/**
 * 记录级动作守卫：按钮可见性与可执行性跟随服务端授权结果，
 * 拒绝时给出明确反馈，不触发写入，也不做重定向循环。
 */
export default function HHActionGate({
  actionId,
  grantedActions,
  onAction,
  recordContextValid = true,
  disabled = false,
  children,
}: HHActionGateProps) {
  const [feedback, setFeedback] = useState('');
  const handleClick = () => {
    const decision = checkRecordAction(grantedActions, actionId, recordContextValid);
    if (!decision.allowed) {
      setFeedback(decision.message ?? '当前记录不允许执行该操作');
      return;
    }
    setFeedback('');
    onAction();
  };
  return (
    <span className="hh-action-gate" data-action={actionId}>
      <Button className="hh-btn" disabled={disabled} onClick={handleClick}>
        {children ?? actionId}
      </Button>
      {feedback ? (
        <span className="hh-status-text" role="alert">
          {feedback}
        </span>
      ) : null}
    </span>
  );
}
