import sample from './iamSamples.json'
import { initialAppClients } from './appClients'
// 所有状态只在当前标签页内存中维护。样本不对应任何真实账户或部署。
export const users = {
  tenant: '林晓',
  member: '周宁',
  reviewer: '苏杭',
  other: '沈禾',
  platform: '顾清',
  release: '许远',
}
export type Persona = keyof typeof users
export const personas: Record<Persona, string> = {
  tenant: '租户管理员',
  member: '普通成员',
  reviewer: '复核成员',
  other: '普通成员 · Q',
  platform: '平台管理员',
  release: '版本核验人',
}
export const A = '接入方 A',
  B = '接入方 B'
export const now = () => new Date().toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' })
export const uid = () => crypto.randomUUID().slice(0, 8)
export const stamp = () => now().slice(0, 16)
export const fields = ['编号', '名称', '联系信息']
export const products = [A, B]
export const options = (items: string[]) => items.map((value) => ({ label: value, value }))
export type Product = {
  ttl?: number
  scopes?: string[]
  name: string
  client: string
  entry: string
  env: string
  pools: string[]
  allowed: string[]
  effective: string[]
  callbacks: string[]
  logout: string[]
  theme: string
  machine: boolean
  enabled: boolean
  version: number
}
export function product(name: string, client: string, pools: string[]): Product {
  const host = 'https://' + client + '.example.test'
  return {
    name,
    client,
    entry: 'Web 入口',
    env: '隔离测试',
    pools,
    allowed: [...pools],
    effective: [...pools],
    callbacks: [host + '/callback'],
    logout: [host + '/logout'],
    theme: name === B ? '青绿' : '经典蓝',
    machine: false,
    enabled: true,
    version: 1,
  }
}
export type Resource = { product: string; module: string; action: string; method: string; path: string }
export const actionKey = (r: Resource) => r.module + ':' + r.action
export const manifest = (product: string): Resource[] =>
  [
    ['工作台', '访问首页', 'GET', '/home'],
    ['工作台', '查看通知', 'GET', '/inbox'],
    ['合成记录', '查看记录', 'GET', '/records'],
    ['合成记录', '新建记录', 'POST', '/records'],
    ['合成记录', '修改记录', 'PATCH', '/records/{id}'],
    ['数据交换', '导出记录', 'POST', '/exports'],
    ['数据交换', '导入记录', 'POST', '/imports'],
    ['附件', '上传文件', 'POST', '/files'],
    ['附件', '下载文件', 'GET', '/files/{id}'],
    ['协作', '提交申请', 'POST', '/requests'],
    ['协作', '复核申请', 'POST', '/reviews'],
  ].map(([module, action, method, path]) => ({ product, module, action, method, path }))
export type GrantScope = { org: string; scope: string; fields: string[]; start: string; end: string }
export type Role = {
  overrides: Record<string, GrantScope>
  id: string
  name: string
  code: string
  product: string
  enabled: boolean
  actions: string[]
  members: string[]
  scope: string
  org: string
  fields: string[]
  start: string
  end: string
  version: number
}
export function newRole(name: string, code: string, product: string): Role {
  return {
    overrides: {},
    id: uid(),
    name,
    code,
    product,
    enabled: true,
    actions: [],
    members: [],
    scope: '本部门',
    org: '运营组',
    fields: ['编号', '名称'],
    start: '',
    end: '',
    version: 1,
  }
}
export type Person = {
  name: string
  pool: string
  active: boolean
  dept: string
  post: string
  extra: string[]
  start: string
  end: string
  history: string[]
}
export function person(name: string, dept = '运营组', pool = 'P'): Person {
  return { name, dept, pool, post: '专员', active: true, extra: [], start: '', end: '', history: [] }
}
export type Ticket = {
  id: string
  subject: string
  definition: string
  version: number
  applicant: string
  steps: string[]
  step: number
  status: string
  history: string[]
  result: string
}
export type Attachment = {
  id: string
  name: string
  size: number
  file?: File
  refs: string[]
  expired: boolean
  owner: string
}
export type Message = {
  id: number
  to: string
  title: string
  body: string
  read: boolean
  time: string
  source?: string
  scene?: string
  category?: string
  pending?: boolean
  archived?: boolean
}
export type Dept = { name: string; parent: string }
export type Rule = { a: string; b: string }
export type Revision = { level: string; key: string; value: string; version: number }
export type Admin = { member: string; org: string; roles: string[]; delegate: boolean }
export function workspace(tenant: string, second = false) {
  const people = [
    person(users.tenant),
    person(users.member),
    person('苏杭', '研发组'),
    person('徐乐', '研发组'),
    person(users.other, '运营组', 'Q'),
  ]
  const roles: Role[] = [
    {
      ...newRole('记录维护员', 'editor', A),
      members: ['周宁'],
      actions: manifest(A)
        .filter((_, i) => [0, 1, 2, 3, 4, 8, 9].includes(i))
        .map(actionKey),
    },
    {
      ...newRole('记录复核员', 'reviewer', A),
      members: ['苏杭'],
      actions: ['工作台:访问首页', '合成记录:查看记录', '协作:复核申请'],
      org: '研发组',
    },
    {
      ...newRole('资料管理员', 'files', B),
      members: ['沈禾', '周宁'],
      actions: ['工作台:访问首页', '附件:上传文件', '附件:下载文件'],
    },
  ]
  if (second) {
    roles[0].actions = ['工作台:访问首页', '合成记录:查看记录']
    roles[2].members = ['沈禾']
  }
  if (tenant === '企业甲') {
    const members = sample.members.filter((m) => m.tenant !== '平台')
    people.push(
      ...members.map((m) => ({ ...person(m.name, m.dept.split(' / ')[0]), active: m.status === '启用' })),
    )
    for (const role of sample.roles.filter((r) => r.product !== '平台治理')) {
      const keys: Record<string, string[]> = sample.grants
      roles.push({
        ...newRole(role.name, role.code, role.product),
        id: role.id,
        members: members.filter((m) => m.roles.includes(role.name)).map((m) => m.name),
        actions: keys[role.id].map((k) => {
          const [id, a] = k.split(':')
          return sample.modules.find((m) => m.id === id)!.name + ':' + a
        }),
      })
    }
  }
  const def = { name: '资料使用申请', version: 1, steps: ['林晓', '苏杭'], enabled: true, published: true }
  const tickets: Ticket[] = [
    {
      id: 'WF-001',
      definition: def.name,
      subject: tenant + ' · 合成资料查阅',
      applicant: '周宁',
      steps: [...def.steps],
      step: 0,
      status: '审批中',
      version: 1,
      history: ['周宁 提交申请'],
      result: '尚无结论',
    },
  ]
  if (tenant === '企业甲') {
    for (const req of sample.requests.filter((r) => r.tenant !== '平台')) {
      const status = req.status === '待复核' ? '审批中' : req.status
      tickets.push({
        id: req.id,
        definition: '权限申请',
        subject: req.role + ' · ' + req.period,
        applicant: req.applicant,
        steps: ['林晓'],
        step: 0,
        status,
        version: 1,
        history: [
          req.applicant + ' 提交 · ' + req.submittedAt + ' · ' + req.reason,
          ...(req.comment ? [req.comment] : []),
        ],
        result: status === '审批中' ? '尚无结论' : status === '已通过' ? '业务结果待核实' : '未执行',
      })
    }
  }
  const today = now().slice(0, 10)
  const inbox: Message[] = people.map(({ name }, i) => ({
    id: i + 1,
    to: name,
    title: name === '林晓' ? '有一项资料申请待处理' : '欢迎加入' + tenant,
    body: name === '林晓' ? '周宁提交了资料使用申请，可在我的待办中复核。' : '您可以在个人中心查看当前权限。',
    read: false,
    time: now(),
  }))
  const platformSeeds = [
    {
      title: '开放平台 · UPSTREAM',
      body: '已恢复 · bb-iot-open-biz-node-2 bb-realtime-gateway.CATALOG 无可用实例。请登录开放平台查看告警详情。',
      scene: 'OPEN_SERVICE_ALERT',
      category: '通知',
      hm: '20:38',
    },
    {
      title: '开放平台 · UPSTREAM',
      body: '告警 · bb-iot-open-biz-node-1 bb-realtime-gateway.CATALOG 无可用实例，请及时处理。',
      scene: 'OPEN_SERVICE_ALERT',
      category: '告警',
      hm: '20:36',
    },
    {
      title: '开放平台 · CLUSTER',
      body: '节点扩容完成 · bb-iot-open-biz 集群已增加 2 个运行节点。',
      scene: 'OPEN_CLUSTER_SCALE',
      category: '通知',
      hm: '20:37',
    },
    {
      title: '开放平台 · CLUSTER',
      body: '节点离线提醒 · bb-iot-open-biz-node-3 心跳中断超过 5 分钟。',
      scene: 'OPEN_CLUSTER_ALERT',
      category: '告警',
      hm: '20:37',
    },
    {
      title: '开放平台 · UPSTREAM',
      body: '已恢复 · bb-iot-open-biz-node-2 上游服务恢复可用。',
      scene: 'OPEN_SERVICE_ALERT',
      category: '通知',
      hm: '19:47',
    },
    {
      title: '审批平台 · 待办提醒',
      body: '您有新的审批待办：企业甲 · 合成资料查阅，请前往我的待办处理。',
      scene: 'APPROVAL_TODO_CREATED',
      category: '待办',
      read: true,
      hm: '19:34',
    },
    {
      title: '消息中心 · 系统公告',
      body: '消息中心将于今晚 23:00 进行例行维护，预计持续 15 分钟。',
      scene: 'SYSTEM_NOTICE',
      category: '公告',
      pending: true,
      hm: '19:10',
    },
    {
      title: '开放平台 · UPSTREAM',
      body: '告警 · bb-iot-open-biz-node-2 上游实例不可用，已自动切换备用节点。',
      scene: 'OPEN_SERVICE_ALERT',
      category: '告警',
      hm: '19:34',
    },
  ]
  let nextMessageId = inbox.length
  for (const { name } of people) {
    for (const seed of platformSeeds) {
      inbox.push({
        id: ++nextMessageId,
        to: name,
        title: seed.title,
        body: seed.body,
        read: !!seed.read,
        pending: !!seed.pending,
        source: seed.title.startsWith('开放平台')
          ? 'bb-iot-open-biz'
          : seed.title.startsWith('审批平台')
            ? 'approval-service'
            : 'message-center',
        scene: seed.scene,
        category: seed.category,
        time: today + ' ' + seed.hm,
      })
    }
  }
  inbox.sort((a, b) => b.time.localeCompare(a.time))
  return {
    people,
    roles,
    admins: (tenant === '企业甲'
      ? sample.admins.map((m) => ({
          member: m.name,
          org: m.organizations[0].split(' / ').at(-1)!,
          roles: roles.filter((r) => m.grantable.includes(r.name)).map((r) => r.id),
          delegate: m.delegate,
        }))
      : []) as Admin[],
    configRows: {} as Record<string, Record<string, string>[]>,
    masks: structuredClone(sample.fields),
    policies: structuredClone(sample.data),
    mfaBound: [] as string[],
    mfa: { enabled: false, roles: [] as string[], accounts: [] as string[], remark: '' },
    preferences: {} as Record<string, boolean>,
    version: 1,
    rules: [{ a: roles[0].id, b: roles[1].id }] as Rule[],
    orgs: [
      { name: '总部', parent: '' },
      { name: '运营组', parent: '总部' },
      { name: '研发组', parent: '总部' },
      { name: '研发中心', parent: '总部' },
      { name: '产品中心', parent: '总部' },
      { name: '财务部', parent: '总部' },
    ] as Dept[],
    dictionaries: products.map((product, i) => ({
      product,
      type: '记录状态',
      code: 'active',
      label: second ? '正常' : '启用',
      order: i + 1,
      enabled: true,
      history: [] as string[],
    })),
    revisions: [
      { level: '租户', key: '单页条数', value: '20', version: 1 },
      { level: '租户', key: '允许导出', value: '开启', version: 1 },
    ] as Revision[],
    files: [
      {
        id: 'F-01',
        name: '合成附件.txt',
        size: 24,
        refs: ['记录 001', '记录 002'],
        expired: false,
        owner: '林晓',
      },
    ] as Attachment[],
    jobs: [
      {
        name: '每日汇总',
        schedule: '每天 09:00',
        owner: 'worker-01',
        gen: 1,
        time: now(),
        running: false,
        paused: false,
        unknown: true,
        retry: 0,
        status: '回执待核对',
      },
    ],
    exports: [] as { id: string; cols: string[]; scope: string; status: string; data: string }[],
    imports: [] as { id: string; count: number; status: string; errors: string[] }[],
    records: [
      { id: '001', name: tenant + ' · 样本一', contact: '138****0012' },
      { id: '002', name: '样本二', contact: '137****0031' },
    ],
    templates: [
      {
        code: 'notice',
        title: '处理结果',
        body: '您的申请已{结果}。',
        vars: '结果',
        version: 1,
        published: true,
      },
    ],
    inbox,
    definitions: [def],
    tickets,
    retention: 180,
  }
}
export type Workspace = ReturnType<typeof workspace>
export function tenant(name: string, status = '已激活', admin = '林晓') {
  return { name, status, admin, recovery: false, step: status === '初始化失败' ? 1 : 3, version: 1 }
}
export type Audit = {
  id: string
  tenant: string
  product: string
  actor: string
  action: string
  detail: string
  result: string
  time: string
}
export function initial() {
  return {
    persona: 'tenant' as Persona,
    pool: 'P',
    tenant: '企业甲',
    product: A,
    activated: false,
    ready: true,
    studio: false,
    logged: true,
    tenants: [tenant('企业甲'), tenant('企业乙'), tenant('企业丙', '初始化失败')],
    spaces: {
      企业甲: workspace('企业甲'),
      企业乙: workspace('企业乙', true),
      企业丙: workspace('企业丙'),
    } as Record<string, Workspace>,
    apps: [
      product(A, 'app-a', ['P']),
      product(B, 'app-b', ['P', 'Q']),
      ...sample.apps.map((a) => {
        const app = product(a.name, a.client, a.host ? ['P'] : [])
        const hosts = a.host ? [a.host, ...(a.multi ? ['m.' + a.host] : [])] : []
        return {
          ...app,
          enabled: a.enabled,
          machine: !a.host,
          callbacks: hosts.map((h) => 'https://' + h + '/auth/callback'),
          logout: hosts.map((h) => 'https://' + h + '/auth/logout'),
        }
      }),
    ],
    appClients: initialAppClients(),
    apiCatalog: structuredClone(sample.apis),
    keys: structuredClone(sample.keys),
    passwordRules: [] as {
      name: string
      rule: string
      target: string
      login: boolean
      days: number
      created: string
    }[],
    resources: [
      ...products.flatMap(manifest),
      ...['有限空间企业工作台', '有限空间监管工作台'].flatMap((product) =>
        sample.modules.flatMap((m) =>
          m.actions.map((action, i) => ({
            product,
            module: m.name,
            action,
            method: 'GET',
            path: '/example/' + m.id + '/' + (i + 1),
          })),
        ),
      ),
    ],
    audits: [
      {
        id: 'HH-001',
        tenant: '企业甲',
        product: A,
        actor: '林晓',
        action: '开通产品',
        detail: '登记合成测试资源',
        result: '成功',
        time: now(),
      },
    ] as Audit[],
    selectedVersion: 0,
    inspectClient: '',
    offline: false,
    cursor: 0,
  }
}
export type State = ReturnType<typeof initial>
export function active(person: { start: string; end: string }, at = stamp()) {
  return (!person.start || person.start <= at) && (!person.end || at < person.end)
}
export function entitled(s: State, name: string, app: string) {
  const w = s.spaces[s.tenant]
  const user = w.people.find((x) => x.name === name)
  return (
    user?.active &&
    active(user) &&
    s.tenants.some((x) => x.name === s.tenant && x.status === '已激活') &&
    s.apps.some((a) => a.name === app && a.enabled && !a.machine && a.effective.includes(user.pool))
  )
}
export function forMember(r: Role, name: string): Role {
  return r.overrides[name] ? { ...r, ...r.overrides[name] } : r
}
export function assigned(s: State, name: string, app: string) {
  return entitled(s, name, app)
    ? s.spaces[s.tenant].roles
        .map((r) => forMember(r, name))
        .filter((r) => r.enabled && r.product === app && r.members.includes(name) && active(r))
    : []
}
export function canUse(s: State, app: string) {
  return (
    s.logged &&
    ['tenant', 'member', 'reviewer', 'other'].includes(s.persona) &&
    entitled(s, users[s.persona], app) &&
    ((s.persona === 'tenant' && products.includes(app)) ||
      assigned(s, users[s.persona], app).some((r) => r.actions.includes('工作台:访问首页')))
  )
}
export function deliver(w: Workspace, to: string, title: string, body: string) {
  w.inbox.unshift({
    id: Math.max(0, ...w.inbox.map((x) => x.id)) + 1,
    to,
    title,
    body,
    read: false,
    time: now(),
  })
}
export function inOrg(w: Workspace, dept: string, ancestor: string) {
  let at = dept
  while (at) {
    if (at === ancestor) return true
    at = w.orgs.find((d) => d.name === at)?.parent || ''
  }
  return false
}
