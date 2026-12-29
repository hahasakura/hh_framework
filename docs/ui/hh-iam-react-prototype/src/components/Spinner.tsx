/** 16 / 28 两档圆头弧线加载指示：0.75s 匀速旋转，减少动态或 data-motion="slow" 降为 1.6s，data-motion="off" 完全静止 */
export function Spinner({ size = 16, className }: { size?: 16 | 28; className?: string }) {
  const c = size / 2
  const r = size === 28 ? 12.5 : 7
  const width = size === 28 ? 3 : 2
  return (
    <svg
      className={'hh-spinner' + (size === 28 ? ' hh-spinner-lg' : '') + (className ? ' ' + className : '')}
      width={size}
      height={size}
      viewBox={`0 0 ${size} ${size}`}
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      <g strokeWidth={width}>
        <circle className="hh-spinner-track" cx={c} cy={c} r={r} />
        <circle
          cx={c}
          cy={c}
          r={r}
          stroke="currentColor"
          strokeLinecap="round"
          pathLength={100}
          strokeDasharray="26 74"
          transform={`rotate(-112 ${c} ${c})`}
        />
      </g>
    </svg>
  )
}
