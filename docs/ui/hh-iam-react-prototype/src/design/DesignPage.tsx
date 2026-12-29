import { useState } from 'react'
import { App, Avatar, Button, Input, Switch, Tabs, type MenuProps } from 'antd'
import {
  ArrowLeftOutlined,
  ControlOutlined,
  DashboardOutlined,
  DeploymentUnitOutlined,
  DownOutlined,
  EllipsisOutlined,
  MoonOutlined,
  PlayCircleOutlined,
  SearchOutlined,
  SunOutlined,
} from '@ant-design/icons'
import { Frame } from '../shell/Frame'
import { useThemeMode } from '../theme-mode'
import { Workspace } from './Workspace'

const nav: MenuProps['items'] = [
  { key: 'home', icon: <DashboardOutlined />, label: '总览' },
  {
    key: 'run',
    icon: <PlayCircleOutlined />,
    label: '仿真运行',
    children: [
      { key: 'monitor', label: '运行监控' },
      { key: 'tasks', label: '仿真任务' },
    ],
  },
  {
    key: 'prepare',
    icon: <DeploymentUnitOutlined />,
    label: '业务准备',
    children: [
      { key: 'objects', label: '业务对象' },
      { key: 'bindings', label: '绑定中心' },
      { key: 'routes', label: '路线' },
    ],
  },
  {
    key: 'settings',
    icon: <ControlOutlined />,
    label: '仿真配置',
    children: [
      { key: 'template', label: '对象类型与模板' },
      { key: 'plugins', label: '协议插件' },
      { key: 'environment', label: '系统与环境' },
    ],
  },
]

const tabs = [
  ['车辆准静态参数', '上线时', 'STATIC'],
  ['高频运行状态', '每 200 ms', 'STATE_HIGHFREQ'],
  ['低频运行状态', '每 1 s', 'STATE_LOWFREQ'],
  ['车辆事件', '事件触发', 'EVENT'],
]

function Frequency() {
  const [tab, setTab] = useState('1')
  const [enabled, setEnabled] = useState(true)
  const [interval, setIntervalText] = useState('200')
  const period = tab === '1' ? interval : '1000'
  const periodic = tab === '1' || tab === '2'
  const invalid = Number(period) < 100 || Number(period) > 1000

  return (
    <section className="surface frequency" aria-label="消息配置">
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={tabs.map(([title, note], i) => ({
          key: String(i),
          label: (
            <div className="frequency-tab">
              {title}
              <small>{i === 1 ? '每 ' + interval + ' ms' : note}</small>
            </div>
          ),
        }))}
      />
      <div className="frequency-bar">
        <label>
          <Switch checked={enabled} onChange={setEnabled} aria-label="启用上报" />
          {enabled ? '已启用' : '已停用'}
        </label>
        {periodic && (
          <>
            <label>
              上报周期
              <Input
                value={period}
                onChange={(e) => setIntervalText(e.target.value.replace(/\D/g, ''))}
                disabled={!enabled || tab !== '1'}
                inputMode="numeric"
                suffix="ms"
                status={invalid ? 'error' : undefined}
              />
            </label>
            <span>
              协议允许 100 ms – 1 s
              {!invalid && enabled && '，每个对象 ' + (1000 / Number(period)).toFixed(1) + ' 条/秒'}
            </span>
          </>
        )}
        <code>VEH2CLOUD_{tabs[Number(tab)][2]}</code>
      </div>
    </section>
  )
}

export function DesignPage() {
  const { message } = App.useApp()
  const { dark, toggleDark } = useThemeMode()
  const [keys, expand] = useState(['run', 'prepare', 'settings'])
  const [current, pick] = useState('template')
  const example = () => message.info({ key: 'demo', content: '样式预览，未连接仿真服务' })
  return (
    <Frame
      title="物联网仿真平台"
      breadcrumbs={['仿真配置', '对象类型与模板', '模板编辑']}
      navigation={{
        items: nav,
        selectedKeys: [current],
        onClick: ({ key }) => pick(key),
        openKeys: keys,
        onOpenChange: expand,
      }}
      tools={
        <>
          <span className="activity">
            <i />1 个任务运行中<span>325 条/秒</span>
          </span>
          <button className="tenant" onClick={example}>
            亦庄车路协同云控平台<b>测试环境</b>
            <DownOutlined />
          </button>
          <Button
            type="text"
            aria-label="查找字段"
            icon={<SearchOutlined />}
            onClick={() => document.getElementById('field-search')?.focus()}
          />
          <Button
            type="text"
            aria-label="主题"
            icon={dark ? <SunOutlined /> : <MoonOutlined />}
            onClick={toggleDark}
          />
          <span className="profile">
            <Avatar size={28}>陈</Avatar>
            <span className="profile-name">陈序</span>
          </span>
        </>
      }
    >
      <div className="hh-page template">
        <div className="titlebar">
          <Button type="text" aria-label="返回" icon={<ArrowLeftOutlined />} onClick={example} />
          <h1>网联车辆 / 默认模板</h1>
          <span className="chip">默认</span>
          <small>车云数据交互 T/CSAE 295.2 1.1.0</small>
          <div className="actions">
            <Button icon={<EllipsisOutlined />} aria-label="更多" onClick={example} />
            <Button onClick={example}>另存为</Button>
            <Button disabled autoInsertSpace={false}>
              保存
            </Button>
          </div>
        </div>
        <Frequency />
        <Workspace />
      </div>
    </Frame>
  )
}
