import React from "react";
import { buildTopology, STATUS_LABELS } from "./topologyModel.mjs";
import "./topology.css";

/**
 * PAGE-027 Studio 拓扑：只读展示应用依赖、启用模块、运行实例、配置摘要与最后核验时间。
 * 仅消费脱敏 plan/verify 结果；不提供任何执行/写入按钮或凭据原文。
 */
export default function TopologyPage({ snapshot, initialAppId = null, nowMs = Date.now() }) {
  const [selectedAppId, setSelectedAppId] = React.useState(initialAppId);
  const model = buildTopology(snapshot, selectedAppId, nowMs);
  const onFilterChange = (event) => {
    const next = event.target.value || null;
    if (next && /^[A-Za-z0-9_-]{1,64}$/.test(next)) setSelectedAppId(next);
  };
  return (
    <main className="hh-topology" aria-label="Studio 只读拓扑">
      <header className="hh-topology__header">
        <h1>Studio 拓扑</h1>
        <label htmlFor="topology-app-filter">按应用筛选</label>
        <select id="topology-app-filter" value={model.selectedApp?.id ?? ""} onChange={onFilterChange}>
          {model.applications.map((app) => <option key={app.id} value={app.id}>{app.name}</option>)}
        </select>
        <p role="status">只读视图 · 最后核验时间：{model.lastVerifiedAt ?? "未知"}</p>
      </header>
      {!model.selectedApp && <p className="hh-topology__empty">未知：未选择或缺少应用信息</p>}
      {model.selectedApp && model.workloads.length === 0 && (
        <p className="hh-topology__empty">未知：当前应用没有可读取的运行依赖</p>
      )}
      {model.selectedApp && (
        <section aria-labelledby="modules-title">
          <h2 id="modules-title">启用模块（逻辑模块）</h2>
          <ul className="hh-topology__modules">
            {model.modules.map((mod) => (
              <li key={mod.id} className={`hh-topology__badge hh-topology__badge--${mod.status}`}>
                <span>{mod.name}</span>
                <span>{STATUS_LABELS[mod.status] ?? "未知"}</span>
                {!mod.componentInstalled && <span>未安装组件</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {model.selectedApp && model.workloads.length > 0 && (
        <section aria-labelledby="workloads-title">
          <h2 id="workloads-title">实际工作负载与实例</h2>
          <ul className="hh-topology__workloads">
            {model.workloads.map((wl) => (
              <li key={wl.id} className="hh-topology__workload">
                <h3>{wl.name} <span className={`hh-topology__badge--${wl.status}`}>{STATUS_LABELS[wl.status] ?? "未知"}</span></h3>
                <dl>
                  <dt>镜像摘要</dt><dd>{wl.image ?? "未知"}</dd>
                  <dt>节点</dt><dd>{wl.nodes.length ? wl.nodes.join("、") : "未知"}</dd>
                  <dt>配置摘要</dt><dd>{wl.configSummary ?? "未知"}</dd>
                  <dt>最后核验时间</dt><dd>{wl.lastVerifiedAt ?? "未知"}</dd>
                </dl>
              </li>
            ))}
          </ul>
        </section>
      )}
      {model.selectedApp && model.instances.length === 0 && model.workloads.length > 0 && (
        <p className="hh-topology__unknown">实例未知：未读取到实际实例，不标记为正常</p>
      )}
    </main>
  );
}
