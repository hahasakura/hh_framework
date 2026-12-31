import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { EMPTY_LAUNCHER_MESSAGE, isRegisteredPath, type Entry } from './shellModel';
import './shell.css';

export interface HHLauncherProps {
  /** 已授权入口列表；未绑定登记路由的入口不会渲染。 */
  items: Entry[];
  /** 当前入口 id，用于高亮与初始焦点。 */
  active?: string;
  onChoose: (id: string) => void;
  onClose: () => void;
}

const COLUMNS = 3;

/**
 * 应用九宫格弹层（CMP-004）：宽 360、三列、格距 12。
 * 支持键盘方向键选择、Enter/Space 确认、Esc 关闭并把焦点还给触发按钮。
 */
export default function HHLauncher({ items, active, onChoose, onClose }: HHLauncherProps) {
  const [open, setOpen] = useState(false);
  const [focusIndex, setFocusIndex] = useState(0);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);

  // 防御性过滤：只允许已登记路由的授权入口进入弹层，公共认证不进入管理九宫格
  const visibleItems = useMemo(
    () => (Array.isArray(items) ? items.filter((item) => Boolean(item?.id) && item.kind !== 'auth' && isRegisteredPath(item.path)) : []),
    [items],
  );

  const closePanel = useCallback(
    (notify: boolean) => {
      setOpen(false);
      if (notify) onClose();
      // Esc 或关闭后焦点返回触发按钮，避免键盘焦点丢失
      triggerRef.current?.focus();
    },
    [onClose],
  );

  const openPanel = useCallback(() => {
    const activeIndex = Math.max(0, visibleItems.findIndex((item) => item.id === active));
    setFocusIndex(activeIndex);
    setOpen(true);
  }, [active, visibleItems]);

  useEffect(() => {
    if (!open) return;
    const target = itemRefs.current[focusIndex] ?? triggerRef.current;
    target?.focus();
  }, [open, focusIndex]);

  const choose = useCallback(
    (id: string) => {
      if (!visibleItems.some((item) => item.id === id)) return;
      onChoose(id);
      setOpen(false);
      onClose();
      triggerRef.current?.focus();
    },
    [onChoose, onClose, visibleItems],
  );

  const handleDialogKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      closePanel(true);
      return;
    }
    const count = visibleItems.length;
    if (count === 0) return;
    if (event.key === 'Enter' || event.key === ' ') {
      const itemId = (event.target as HTMLElement | null)?.getAttribute('data-entry-id');
      if (itemId) {
        event.preventDefault();
        choose(itemId);
      }
      return;
    }
    let next = focusIndex;
    if (event.key === 'ArrowRight') next = (focusIndex + 1) % count;
    else if (event.key === 'ArrowLeft') next = (focusIndex - 1 + count) % count;
    else if (event.key === 'ArrowDown') next = Math.min(focusIndex + COLUMNS, count - 1);
    else if (event.key === 'ArrowUp') next = Math.max(focusIndex - COLUMNS, 0);
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = count - 1;
    if (next !== focusIndex) {
      event.preventDefault();
      setFocusIndex(next);
    }
  };

  return (
    <div className="hh-launcher">
      <button
        ref={triggerRef}
        type="button"
        className="hh-launcher-trigger"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label="应用九宫格"
        data-testid="launcher-trigger"
        onClick={() => (open ? closePanel(true) : openPanel())}
      >
        <span className="hh-launcher-dots" aria-hidden="true">
          {Array.from({ length: 9 }).map((_, index) => (
            <span key={index} />
          ))}
        </span>
        <span className="hh-launcher-trigger-label">应用</span>
      </button>

      {open ? (
        <div
          className="hh-launcher-panel"
          role="dialog"
          aria-modal="false"
          aria-label="应用九宫格"
          onKeyDown={handleDialogKeyDown}
        >
          <div className="hh-launcher-head">
            <strong>切换应用</strong>
            <button type="button" className="hh-launcher-close" aria-label="关闭应用切换" onClick={() => closePanel(true)}>
              关闭
            </button>
          </div>
          {visibleItems.length === 0 ? (
            <p className="hh-launcher-empty" role="status">
              {EMPTY_LAUNCHER_MESSAGE}
            </p>
          ) : (
            <ul className="hh-launcher-grid" role="menu" aria-label="应用九宫格">
              {visibleItems.map((item, index) => {
                const selected = item.id === active;
                return (
                  <li key={item.id} role="none">
                    <button
                      ref={(element) => {
                        itemRefs.current[index] = element;
                      }}
                      type="button"
                      role="menuitem"
                      className={`hh-launcher-item${selected ? ' hh-launcher-item-active' : ''}`}
                      data-entry-id={item.id}
                      tabIndex={index === focusIndex ? 0 : -1}
                      aria-current={selected ? 'page' : undefined}
                      onFocus={() => setFocusIndex(index)}
                      onClick={() => choose(item.id)}
                    >
                      <span className="hh-launcher-item-title">{item.title}</span>
                      <span className="hh-launcher-item-meta">{selected ? '当前入口' : item.appId.toUpperCase()}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      ) : null}
    </div>
  );
}
