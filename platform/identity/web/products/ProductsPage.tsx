/**
 * U07 产品入口与资源目录页：左侧可搜索资源树，右侧展示详情与已绑定接口。
 * 切换产品时立即清空资源选择，禁止沿用旧产品的上下文。
 */
import React, { useMemo, useState } from 'react';
import HHStatus from '../../../../foundation/web/components/HHStatus';
import {
  buildResourceTree,
  filterByProduct,
  searchResources,
  type ResourceEntry,
  type ResourceView,
} from '../directory/model';

export interface ProductsPageProps {
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  products?: ReadonlyArray<{ id: string; name: string }>;
  resources?: readonly ResourceEntry[];
  boundViews?: readonly ResourceView[];
  onRetry?: () => void;
}

/** 资源详情只展示节点自身接口与该产品下的资源清单，不跨产品混用。 */
export default function ProductsPage({
  phase = 'ready',
  requestId,
  products = [],
  resources = [],
  boundViews = [],
  onRetry,
}: ProductsPageProps) {
  const [productId, setProductId] = useState(products[0]?.id ?? '');
  const [selectedId, setSelectedId] = useState('');
  const [keyword, setKeyword] = useState('');

  const filtered = useMemo(() => {
    const scoped = filterByProduct(resources, productId);
    return searchResources(scoped, keyword);
  }, [resources, productId, keyword]);
  const tree = useMemo(() => buildResourceTree(filtered), [filtered]);
  const selected = filtered.find((item) => item.id === selectedId);
  const bound = boundViews.filter((view) => view.productId === productId && view.id === selected?.id);
  const interfaceList = bound.flatMap((view) => view.boundInterfaces);

  if (phase !== 'ready') {
    return (
      <main className="hh-products" aria-label="产品入口与资源目录">
        <HHStatus phase={phase} requestId={requestId} onRetry={onRetry} />
      </main>
    );
  }

  return (
    <main className="hh-products" aria-label="产品入口与资源目录">
      <header>
        <h1>产品入口与资源目录</h1>
        <label>
          选择产品
          <select
            aria-label="选择产品"
            value={productId}
            onChange={(event) => {
              setProductId(event.target.value);
              // 切换产品后清空资源选择，避免保留旧产品详情
              setSelectedId('');
              setKeyword('');
            }}
          >
            {products.map((product) => (
              <option key={product.id} value={product.id}>{product.name}</option>
            ))}
          </select>
        </label>
        <label>
          搜索资源
          <input aria-label="搜索资源" value={keyword} onChange={(event) => setKeyword(event.target.value)} />
        </label>
      </header>

      {products.length === 0 ? <HHStatus phase="empty" emptyText="暂无已开通产品" /> : null}

      <div>
        <nav aria-label="资源树">
          <h2>资源树</h2>
          {tree.length === 0 ? <HHStatus phase="empty" emptyText="当前产品暂无资源" /> : null}
          <ul>
            {tree.map((node) => (
              <li key={node.id}>
                <button type="button" aria-pressed={selectedId === node.id} onClick={() => setSelectedId(node.id)}>
                  {node.name}
                </button>
                {node.children.length > 0 ? (
                  <ul>
                    {node.children.map((child) => (
                      <li key={child.id}>
                        <button
                          type="button"
                          aria-pressed={selectedId === child.id}
                          onClick={() => setSelectedId(child.id)}
                        >
                          {child.name}
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            ))}
          </ul>
        </nav>

        <section aria-label="资源详情">
          <h2>资源详情</h2>
          {!selected ? (
            <HHStatus phase="empty" emptyText="请选择功能节点" />
          ) : (
            <>
              <p>节点：{selected.name}</p>
              <p>标识：{selected.id}</p>
              <p>方法：{selected.method ?? '不适用'}</p>
              <p>路径：{selected.path ?? '不适用'}</p>
              <p>接口数量：{interfaceList.length}</p>
              <ul aria-label="已绑定接口">
                {interfaceList.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </>
          )}
        </section>
      </div>
    </main>
  );
}
