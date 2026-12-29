import type { Dispatch, SetStateAction } from 'react'
import { Button, Card, Empty, Input, Select, Tag, Tooltip } from 'antd'
import {
  DownOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  RightOutlined,
  SafetyCertificateOutlined,
  SearchOutlined,
  TeamOutlined,
} from '@ant-design/icons'
import type { Role } from '../../config/mockData'
import type { selectRoleGroups } from './roleUtils'

type RoleGroups = ReturnType<typeof selectRoleGroups>

/** 角色列表侧栏：搜索、状态筛选、按产品分组折叠与未保存标记 */
export function RoleListPanel({
  roles,
  roleGroups,
  closedGroups,
  setClosedGroups,
  searchRole,
  setSearchRole,
  roleStatus,
  setRoleStatus,
  isRoleFiltered,
  filteredRoleCount,
  activeRole,
  changed,
  getRoleMembers,
  changeRole,
}: {
  roles: Role[]
  roleGroups: RoleGroups
  closedGroups: string[]
  setClosedGroups: Dispatch<SetStateAction<string[]>>
  searchRole: string
  setSearchRole: Dispatch<SetStateAction<string>>
  roleStatus: 'all' | 'enabled' | 'disabled'
  setRoleStatus: Dispatch<SetStateAction<'all' | 'enabled' | 'disabled'>>
  isRoleFiltered: boolean
  filteredRoleCount: number
  activeRole: string
  changed: number
  getRoleMembers: (id: string) => string[]
  changeRole: (id: string) => void
}) {
  return (
    <Card className="role-sidebar" variant="borderless">
                <div className="role-list-heading">
                  <div>
                    <b>角色列表</b>
                    <Tag>{roles.length}</Tag>
                  </div>
                  <Tooltip title={closedGroups.length ? '展开所有分组' : '收起所有分组'}>
                    <Button
                      type="text"
                      size="small"
                      icon={closedGroups.length ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
                      onClick={() =>
                        setClosedGroups(closedGroups.length ? [] : roleGroups.map((g) => g.product))
                      }
                    />
                  </Tooltip>
                </div>
                <div className="role-list-filters">
                  <Input
                    prefix={<SearchOutlined />}
                    placeholder="搜索角色名称、编码或产品"
                    value={searchRole}
                    onChange={(e) => {
                      setSearchRole(e.target.value)
                      setClosedGroups([])
                    }}
                    allowClear
                    aria-label="搜索角色"
                  />
                  <div className="role-filter-line">
                    <Select
                      value={roleStatus}
                      aria-label="角色状态"
                      onChange={setRoleStatus}
                      options={[
                        { label: '全部状态', value: 'all' },
                        { label: '已启用', value: 'enabled' },
                        { label: '已停用', value: 'disabled' },
                      ]}
                    />
                    <Button
                      type="text"
                      disabled={!isRoleFiltered}
                      onClick={() => {
                        setSearchRole('')
                        setRoleStatus('all')
                      }}
                    >
                      重置
                    </Button>
                  </div>
                </div>
                <div className="role-scroll" aria-label="按产品分组的角色列表">
                  {roleGroups.map((group) => {
                    const open = !closedGroups.includes(group.product)
                    return (
                      <section className="role-group" key={group.product}>
                        <button
                          type="button"
                          className="role-group-toggle"
                          aria-expanded={open}
                          onClick={() =>
                            setClosedGroups((p) =>
                              open ? [...p, group.product] : p.filter((g) => g !== group.product),
                            )
                          }
                        >
                          {open ? <DownOutlined /> : <RightOutlined />}
                          <span>{group.product}</span>
                          <Tooltip title={`该产品共 ${group.total} 个角色，当前匹配 ${group.items.length} 个`}>
                            <small>
                              {isRoleFiltered ? `${group.items.length} / ${group.total}` : group.total}
                            </small>
                          </Tooltip>
                        </button>
                        {open && (
                          <div className="role-group-items">
                            {group.items.map((r) => (
                              <button
                                type="button"
                                key={r.id}
                                className={`role-row role-list-item ${activeRole === r.id ? 'selected' : ''}`}
                                aria-pressed={activeRole === r.id}
                                onClick={() => changeRole(r.id)}
                              >
                                <span className="role-list-icon">
                                  <SafetyCertificateOutlined />
                                </span>
                                <span className="role-list-copy">
                                  <span className="role-list-name" title={r.name}>
                                    {r.name}
                                  </span>
                                  <span className="role-list-code" title={r.code}>
                                    {r.code}
                                  </span>
                                </span>
                                <span className="role-list-meta">
                                  {!r.enabled && <span className="role-disabled-label">停用</span>}
                                  <Tooltip title={`关联 ${getRoleMembers(r.id).length} 位成员`}>
                                    <span className="role-list-members">
                                      <TeamOutlined />
                                      {getRoleMembers(r.id).length}
                                    </span>
                                  </Tooltip>
                                  {r.id === activeRole && changed > 0 && (
                                    <Tooltip title="当前角色有未保存的权限修改">
                                      <i className="role-unsaved-dot" />
                                    </Tooltip>
                                  )}
                                </span>
                              </button>
                            ))}
                          </div>
                        )}
                      </section>
                    )
                  })}
                  {!filteredRoleCount && (
                    <div className="role-list-empty">
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的角色" />
                      <Button
                        onClick={() => {
                          setSearchRole('')
                          setRoleStatus('all')
                        }}
                      >
                        清除筛选
                      </Button>
                    </div>
                  )}
                </div>
                <div className="role-list-footer">
                  <span>
                    {isRoleFiltered
                      ? `匹配 ${filteredRoleCount} / ${roles.length} 个角色`
                      : `共 ${roles.length} 个角色 · ${roleGroups.length} 个产品`}
                  </span>
                  <small>按产品分组</small>
                </div>
              </Card>
  )
}
