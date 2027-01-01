import React from 'react';
import './definition.css';

export interface DefinitionViewProps {
  definitionId: string;
  versions: { version: number; nodes: { id: string; name: string; approvers: string[] }[]; effectiveFrom: string; effectiveTo: string }[];
  selectedVersion: number;
  onSelectVersion: (version: number) => void;
}

/** M04 版本化审批定义页面：展示历史版本与只读审批图，发布版本不可原地编辑。 */
export default function DefinitionPage(props: DefinitionViewProps) {
  const current = props.versions.find((v) => v.version === props.selectedVersion) ?? props.versions[0];
  return (
    <main className="hh-definition-page" aria-label="审批定义版本">
      <header className="hh-definition-header">
        <h1>审批定义：{props.definitionId}</h1>
        <span className="hh-definition-readonly">已发布版本只读</span>
      </header>
      <nav className="hh-definition-versions" aria-label="版本列表">
        {props.versions.map((v) => (
          <button key={v.version} type="button" aria-pressed={v.version === props.selectedVersion} onClick={() => props.onSelectVersion(v.version)}>
            v{v.version}
          </button>
        ))}
      </nav>
      {current ? (
        <section className="hh-definition-nodes" aria-label="审批节点">
          <p>生效时间（含起不含止）：{current.effectiveFrom} 至 {current.effectiveTo}</p>
          <ol>
            {current.nodes.map((node) => (
              <li key={node.id}>{node.name}（{node.id}）：{node.approvers.join('、')}</li>
            ))}
          </ol>
        </section>
      ) : (
        <div className="hh-definition-empty" role="status">暂无已发布版本</div>
      )}
    </main>
  );
}
