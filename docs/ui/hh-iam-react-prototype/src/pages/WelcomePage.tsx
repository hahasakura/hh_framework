import { Card, Avatar, Button, Space, Switch, Tag, Descriptions, Alert, Row, Col } from 'antd'
import { ArrowRightOutlined, ReloadOutlined } from '@ant-design/icons'
import { DesignIcon } from '../components/DesignIcon'
import { useHH } from '../shell/context'
import { home, useIdentities } from '../shell/context'
import { personas, Persona, users } from '../config/mockData'
export function WelcomePage() {
  const { s, set, go, message } = useHH()
  const identify = useIdentities()
  return (
    <>
      <Row className="welcome-grid" gutter={[0, 12]}>
        <Col xs={24} xl={16}>
          <div className="hh-stack">
            <Card
              variant="borderless"
              className="hh-hero"
              title={
                <span>
                  基础运行页<Tag color="blue">V3.1</Tag>
                </span>
              }
              extra={
                <Button
                  type="text"
                  aria-label="刷新状态"
                  icon={<ReloadOutlined />}
                  onClick={() => message.info(s.ready ? '样本服务已就绪 · hh-31-local' : '服务尚未就绪')}
                >
                  刷新状态
                </Button>
              }
            >
              <h1>统一服务工作台</h1>
              <p>从企业开通到成员授权，再到审批、通知与版本核验。所有操作仅保留在此标签页。</p>
              <Space wrap>
                <Button
                  type="primary"
                  disabled={!s.ready}
                  onClick={() => go(s.logged ? home(s.persona) : '/login')}
                >
                  {s.logged ? '进入工作台' : '登录工作台'} <ArrowRightOutlined />
                </Button>
                <Button disabled={!s.ready} onClick={() => go('/login')}>
                  品牌登录
                </Button>
                <Button disabled={!s.ready} onClick={() => go('/activate')}>
                  首次激活
                </Button>
              </Space>
              <small>刷新浏览器可重置本次操作</small>
            </Card>
            <Card variant="borderless" className="hh-personas" title="选择演示身份">
              {(Object.keys(personas) as Persona[]).map((id, i) => (
                <button
                  disabled={!s.ready}
                  className={'hh-choice' + (s.logged && s.persona === id ? ' selected' : '')}
                  aria-pressed={s.logged && s.persona === id}
                  key={id}
                  onClick={() => identify(id)}
                >
                  <Avatar size={28}>{users[id][0]}</Avatar>
                  <b>{personas[id]}</b>
                  <small>
                    {
                      [
                        '组织、角色、审计与通用服务',
                        '查看本人权限，发起和跟进申请',
                        '复核第二个节点，查看历史结论',
                        '切换至用户池 Q，仅接入方 B',
                        '企业开通、应用接入与资源同步',
                        '只读核对声明、构建与实际部署',
                      ][i]
                    }
                  </small>
                  {s.logged && s.persona === id ? <DesignIcon name="CheckCircle" /> : <ArrowRightOutlined />}
                </button>
              ))}
            </Card>
          </div>
        </Col>
        <Col xs={24} xl={8}>
          <div className="hh-stack">
            <Card
              title="服务状态"
              variant="borderless"
              extra={<Tag color={s.ready ? 'success' : 'warning'}>{s.ready ? '已就绪' : '未就绪'}</Tag>}
            >
              <Descriptions
                size="small"
                column={1}
                items={[
                  { label: '服务版本', children: 'V0.1 · 合成样本' },
                  { label: '摘要', children: 'hh-31-local' },
                  { label: '身份验证', children: '本地模拟' },
                  {
                    label: '模拟未就绪',
                    children: (
                      <Switch
                        checked={!s.ready}
                        onChange={(v) =>
                          set((d) => {
                            d.ready = !v
                          })
                        }
                      />
                    ),
                  },
                ]}
              />
            </Card>
            <Card
              title="选做工具"
              variant="borderless"
              extra={
                <Switch
                  aria-label="启用 Studio 预览"
                  checked={s.studio}
                  onChange={(v) =>
                    set((d) => {
                      d.studio = v
                    })
                  }
                />
              }
            >
              <p>独立预览拓扑、证书引用与发布面板，仅展示合成数据。</p>
              {s.studio && (
                <Button block disabled={!s.ready} onClick={() => identify('release', '/studio/topology')}>
                  进入 Studio
                </Button>
              )}
            </Card>
            <Alert
              type="info"
              showIcon
              title="不接入真实服务"
              description="请仅使用合成数据。此处的状态和回执用于演示，不会改变开发进度。"
            />
          </div>
        </Col>
      </Row>
    </>
  )
}
