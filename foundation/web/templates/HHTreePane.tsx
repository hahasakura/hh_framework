/**
 * HHTreePane（CMP-009）：栏宽 288、行高 36 的树形导航模板。
 * 支持搜索过滤、方向键展开/收起与 Enter/Space 选择；切换节点清空旧详情。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  filterTree,
  findTreeNode,
  switchTreeSelection,
  type TreeSelectionState,
  type TreeNode,
} from '../schema/templateSchema';
import './template.css';

export interface HHTreePaneProps {
  nodes: TreeNode[];
  active?: string;
  onPick: (id: string) => void;
  title?: string;
}

interface FlatEntry {
  node: TreeNode;
  depth: number;
  parentId: string | null;
}

export default function HHTreePane({ nodes, active, onPick, title = '节点导航' }: HHTreePaneProps) {
  const [keyword, setKeyword] = useState('');
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const [focusedId, setFocusedId] = useState<string | null>(active ?? null);
  const [selection, setSelection] = useState<TreeSelectionState>({
    activeId: active ?? null,
    detail: null,
    loading: false,
  });
  const itemRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const searching = keyword.trim() !== '';
  const visibleNodes = useMemo(() => filterTree(nodes, keyword), [nodes, keyword]);

  useEffect(() => {
    setSelection((previous) => ({ ...previous, activeId: active ?? null, detail: null, loading: false }));
    // active 被清空时同步清除焦点，避免全部树节点都失去 tabIndex=0
    setFocusedId(active ?? null);
  }, [active]);

  // 搜索时展开全部命中路径，清空搜索后恢复原展开集合
  const isExpanded = (node: TreeNode): boolean => searching || expanded.has(node.id);

  const flatten = (): FlatEntry[] => {
    const entries: FlatEntry[] = [];
    const walk = (items: readonly TreeNode[], depth: number, parentId: string | null) => {
      for (const node of items) {
        entries.push({ node, depth, parentId });
        if (node.children && node.children.length > 0 && isExpanded(node)) {
          walk(node.children, depth + 1, node.id);
        }
      }
    };
    walk(visibleNodes, 0, null);
    return entries;
  };

  const entries = flatten();
  // 当前焦点节点可能被搜索过滤掉，此时回退到首个可见节点保证键盘可进入
  const focusVisible = entries.some(({ node }) => node.id === focusedId);

  const focusNode = (id: string | null) => {
    if (!id) return;
    setFocusedId(id);
    setTimeout(() => itemRefs.current.get(id)?.focus?.(), 0);
  };

  const toggleExpand = (node: TreeNode, next?: boolean) => {
    if (!node.children || node.children.length === 0) return;
    setExpanded((previous) => {
      const copy = new Set(previous);
      const shouldExpand = next ?? !copy.has(node.id);
      if (shouldExpand) copy.add(node.id);
      else copy.delete(node.id);
      return copy;
    });
  };

  const pick = (node: TreeNode) => {
    setSelection((previous) => switchTreeSelection(previous, node.id));
    setFocusedId(node.id);
    onPick(node.id);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, node: TreeNode, index: number) => {
    const parentId = entries[index]?.parentId ?? null;
    const hasChildren = Boolean(node.children && node.children.length > 0);
    // 搜索态下界面强制展开全部命中路径，键盘判定需与渲染状态保持一致
    const opened = hasChildren ? isExpanded(node) : false;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      focusNode(entries[Math.min(index + 1, entries.length - 1)]?.node.id ?? node.id);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      focusNode(entries[Math.max(index - 1, 0)]?.node.id ?? node.id);
    } else if (event.key === 'ArrowRight') {
      event.preventDefault();
      if (hasChildren && !opened) {
        toggleExpand(node, true);
      } else if (hasChildren && node.children?.[0]) {
        focusNode(node.children[0].id);
      }
    } else if (event.key === 'ArrowLeft') {
      event.preventDefault();
      if (hasChildren && opened && !searching) {
        toggleExpand(node, false);
      } else if (parentId) {
        focusNode(parentId);
      }
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      pick(node);
    } else if (event.key === 'Home') {
      event.preventDefault();
      focusNode(entries[0]?.node.id ?? null);
    } else if (event.key === 'End') {
      event.preventDefault();
      focusNode(entries[entries.length - 1]?.node.id ?? null);
    }
  };

  const selectedNode = selection.activeId ? findTreeNode(nodes, selection.activeId) : null;

  return (
    <aside className="hh-template hh-tree-pane" aria-label={title}>
      <label className="hh-tree-search">
        <span className="hh-tree-search-label">搜索节点</span>
        <input
          className="hh-tree-search-input"
          type="search"
          aria-label="搜索节点"
          value={keyword}
          placeholder="输入节点名称"
          onChange={(event) => setKeyword(event.target.value)}
        />
      </label>
      {entries.length === 0 ? (
        <p className="hh-tree-empty" role="status">未找到匹配节点</p>
      ) : (
        <div role="tree" aria-label="节点树" className="hh-tree">
          {entries.map(({ node, depth }, index) => {
            const hasChildren = Boolean(node.children && node.children.length > 0);
            const opened = hasChildren && (searching || expanded.has(node.id));
            const selected = selection.activeId === node.id || active === node.id;
            return (
              <button
                key={node.id}
                type="button"
                role="treeitem"
                aria-level={depth + 1}
                aria-selected={selected}
                aria-expanded={hasChildren ? opened : undefined}
                tabIndex={focusedId === node.id || (!focusVisible && index === 0) ? 0 : -1}
                ref={(element) => {
                  if (element) itemRefs.current.set(node.id, element);
                  else itemRefs.current.delete(node.id);
                }}
                className={`hh-tree-node${selected ? ' hh-tree-node-selected' : ''}`}
                style={{ paddingLeft: `${12 + depth * 16}px` }}
                onClick={() => pick(node)}
                onDoubleClick={() => toggleExpand(node)}
                onFocus={() => setFocusedId(node.id)}
                onKeyDown={(event) => handleKeyDown(event, node, index)}
              >
                <span className="hh-tree-arrow" aria-hidden="true">
                  {hasChildren ? (opened ? '▾' : '▸') : '·'}
                </span>
                <span className="hh-tree-label">{node.label}</span>
              </button>
            );
          })}
        </div>
      )}
      {selection.loading && selectedNode ? (
        <p className="hh-tree-status" role="status">
          已切换至「{selectedNode.label}」，旧详情已清空
        </p>
      ) : null}
    </aside>
  );
}
