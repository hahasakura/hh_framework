import React from "react";
import { assembleShell, enterWorkspace, sanitizeText, BOUNDARY } from "./hostModel.mjs";

/**
 * PAGE-027 宿主壳（W03）：独立启动入口、已登记路由与扩展、授权代次、离线回放宿主。
 * 只读展示授权投影与脱敏快照；不提供写入或执行入口，在线读取只经同源 BFF。
 * 本组件只渲染视图状态，发布结论由对应上游与联调卡片复核。
 */
export default function StudioShell({ shell, entry, rawNote = "" }) {
  const model = shell ?? assembleShell({});
  const current = entry ?? enterWorkspace({ scenario: "no_project" });
  const snapshotApplications = current.snapshot?.applications ?? [];
  const safeNote = sanitizeText(rawNote);

  return (
    <main className="hh-host" aria-label="Studio 工作台宿主">
      <header className="hh-host__header">
        <h1>HH Deploy Studio 宿主</h1>
        <p role="status">
          独立工程壳 · 版本 {model.entry.version} · 边界 {BOUNDARY}
        </p>
      </header>

      <section aria-labelledby="host-routes-title">
        <h2 id="host-routes-title">已登记路由</h2>
        <ul className="hh-host__routes">
          {model.routes.map((route) => <li key={route}>{route}</li>)}
        </ul>
      </section>

      <section aria-labelledby="host-extensions-title">
        <h2 id="host-extensions-title">已注册扩展</h2>
        {model.extensions.length === 0 && <p className="hh-host__empty">暂无已注册扩展</p>}
        <ul className="hh-host__extensions">
          {model.extensions.map((ext) => (
            <li key={ext.id}>
              <span>{ext.name}</span>
              <span>{ext.kind}</span>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="host-auth-title">
        <h2 id="host-auth-title">授权代次</h2>
        {model.authorization ? (
          <p>
            代次 {model.authorization.generation} · 主体 {model.authorization.subject}
          </p>
        ) : (
          <p className="hh-host__empty">未授权：正文已清空，仅保留宿主引导</p>
        )}
      </section>

      <section aria-labelledby="host-replay-title">
        <h2 id="host-replay-title">离线回放宿主</h2>
        <p>
          快照绑定：{model.offlineReplay.bound ? "是" : "否"} · 可读：
          {model.offlineReplay.readable ? "是" : "否"}
        </p>
        <p>
          {model.onlineExecutor ? "在线执行器已登记描述符，未启动" : "在线执行器未加载（离线或未授权）"}
        </p>
      </section>

      <section aria-labelledby="host-entry-title">
        <h2 id="host-entry-title">进入场景</h2>
        <p className="hh-host__guidance">{current.guidance}</p>
        {snapshotApplications.length > 0 && (
          <ul className="hh-host__snapshot">
            {snapshotApplications.map((app) => (
              <li key={app.id}>{app.name}</li>
            ))}
          </ul>
        )}
        {safeNote && <p className="hh-host__note">{safeNote}</p>}
      </section>
    </main>
  );
}
