// 应用接入的演示样本。全部为合成数据，仅用于交互原型展示。
export type AppClientType = 'confidential' | 'public'
export type AppGrant = 'authorization_code' | 'refresh_token' | 'client_credentials'
export type AppClient = {
  id: string
  name: string
  clientId: string
  enabled: boolean
  clientType: AppClientType
  /** 登录回调域名（不含协议与路径） */
  callbacks: string[]
  protocol: 'OAuth 2.0' | 'OIDC'
  pkce: boolean
  /** 访问令牌有效期（秒） */
  accessTokenTtl: number
  /** 刷新令牌有效期（秒） */
  refreshTokenTtl: number
  secret: string
  grants: AppGrant[]
  requireConsent: boolean
  scopes: string[]
  updatedAt: string
}

function serviceClient(name: string, clientId: string, updatedAt: string): AppClient {
  return {
    id: clientId,
    name,
    clientId,
    enabled: true,
    clientType: 'confidential',
    callbacks: [],
    protocol: 'OAuth 2.0',
    pkce: false,
    accessTokenTtl: 300,
    refreshTokenTtl: 2592000,
    secret: 'sc_' + clientId.replace(/[^a-z0-9]/g, '').slice(0, 18) + '9f4c2a',
    grants: ['client_credentials'],
    requireConsent: false,
    scopes: ['internal', 'iam.token.validate'],
    updatedAt,
  }
}

function browserClient(name: string, clientId: string, callbacks: string[], updatedAt: string): AppClient {
  return {
    id: clientId,
    name,
    clientId,
    enabled: true,
    clientType: 'public',
    callbacks,
    protocol: 'OIDC',
    pkce: true,
    accessTokenTtl: 1800,
    refreshTokenTtl: 2592000,
    secret: '',
    grants: ['authorization_code', 'refresh_token'],
    requireConsent: true,
    scopes: ['internal', 'iam.token.validate', 'openid', 'profile'],
    updatedAt,
  }
}

/** 45 个应用：前 8 个与参考截图列表顺序一致 */
export function initialAppClients(): AppClient[] {
  return [
    // 1-8：参考截图可见行
    browserClient(
      '禾味智慧食堂管理端',
      'bb-canteen-admin-ui',
      ['canteen-admin.hahasakura.tech', 'canteen-admin-hq.hahasakura.tech', 'canteen-admin-test.hahasakura.tech'],
      '2026/12/18 12:10',
    ),
    serviceClient('禾味食堂服务身份', 'bb-canteen-biz-service', '2026/12/18 12:12'),
    serviceClient('Open Platform Billing (Local)', 'bb-open-billing-service', '2026/12/18 12:14'),
    browserClient(
      '云枢视频监控平台',
      'bb-traffic-video-ui',
      ['traffic-video.hahasakura.tech', 'traffic-video-hub.hahasakura.tech', 'traffic-video-edge.hahasakura.tech'],
      '2026/12/18 12:16',
    ),
    serviceClient('云枢视频服务身份', 'bb-traffic-video-biz-service', '2026/12/18 12:16'),
    serviceClient('企业仿真平台运行面服务身份', 'bb-simulation-runtime-srv-service', '2026/12/18 12:18'),
    browserClient('物联网仿真平台', 'bb-simulation-ui', ['localhost:5199', 'simulation.hahasakura.tech'], '2026/12/18 12:20'),
    serviceClient('企业仿真平台控制面服务身份', 'bb-simulation-control-srv-service', '2026/12/18 12:22'),
    // 9-16：其他业务端与服务身份
    browserClient('禾味智慧食堂门店端', 'bb-canteen-store-ui', ['canteen-store.hahasakura.tech', 'localhost:5180'], '2026/12/17 17:40'),
    browserClient('禾味智慧食堂收银台', 'bb-canteen-pos-ui', ['canteen-pos.hahasakura.tech'], '2026/12/17 16:22'),
    browserClient('接入方 A', 'app-a', ['app-a.hahasakura.tech'], '2026/12/16 11:05'),
    browserClient('接入方 B', 'app-b', ['app-b.hahasakura.tech', 'localhost:5173'], '2026/12/16 10:48'),
    browserClient('有限空间监管工作台', 'confined-supervisor-ui', ['confined-supervisor.hahasakura.tech'], '2026/12/15 15:30'),
    browserClient('有限空间企业工作台', 'confined-enterprise-ui', ['confined-enterprise.hahasakura.tech', 'confined-enterprise-h5.hahasakura.tech'], '2026/12/15 15:12'),
    browserClient('统一能力开放平台', 'open-platform-ui', ['open-platform.hahasakura.tech', 'open-h5.hahasakura.tech'], '2026/12/15 10:20'),
    serviceClient('通用支撑平台基础服务', 'foundation-core-service', '2026/12/15 09:40'),
    // 17-26：平台管理端与服务身份
    browserClient('统一身份认证平台管理端', 'iam-admin-ui', ['iam-admin.hahasakura.tech'], '2026/12/14 18:10'),
    serviceClient('统一身份认证平台服务身份', 'iam-core-service', '2026/12/14 18:02'),
    browserClient('审批平台管理端', 'approval-admin-ui', ['approval-admin.hahasakura.tech'], '2026/12/14 16:35'),
    serviceClient('审批平台服务身份', 'approval-biz-service', '2026/12/14 16:20'),
    browserClient('实时网关监控平台', 'gateway-console-ui', ['gateway-console.hahasakura.tech', 'gateway-console-2.hahasakura.tech'], '2026/12/14 14:08'),
    serviceClient('实时网关服务身份', 'gateway-biz-service', '2026/12/14 13:50'),
    browserClient('任务中心管理端', 'task-center-ui', ['task-center.hahasakura.tech'], '2026/12/13 17:26'),
    serviceClient('任务中心服务身份', 'task-center-service', '2026/12/13 17:12'),
    browserClient('消息中心管理端', 'message-center-ui', ['message-center.hahasakura.tech'], '2026/12/13 15:40'),
    serviceClient('消息中心服务身份', 'message-center-service', '2026/12/13 15:28'),
    // 27-36：业务平台
    browserClient('CRM 客户运营平台', 'crm-console-ui', ['crm.hahasakura.tech', 'crm-mobile.hahasakura.tech'], '2026/12/12 16:10'),
    serviceClient('CRM 服务身份', 'crm-biz-service', '2026/12/12 15:52'),
    browserClient('智慧人力平台', 'hr-console-ui', ['hr.hahasakura.tech'], '2026/12/12 11:24'),
    serviceClient('智慧人力服务身份', 'hr-biz-service', '2026/12/12 11:08'),
    browserClient('业财一体化平台', 'finance-console-ui', ['finance.hahasakura.tech'], '2026/12/11 17:00'),
    serviceClient('业财一体化服务身份', 'finance-biz-service', '2026/12/11 16:42'),
    browserClient('设备管理平台', 'device-console-ui', ['device.hahasakura.tech', 'device-edge.hahasakura.tech'], '2026/12/11 14:30'),
    serviceClient('设备管理平台服务身份', 'device-biz-service', '2026/12/11 14:12'),
    browserClient('统一能力开放管理台', 'open-admin-ui', ['open-admin.hahasakura.tech'], '2026/12/10 18:05'),
    serviceClient('统一能力开放服务', 'iot-open-enterprise-service', '2026/12/10 17:48'),
    // 37-45：基础服务身份
    serviceClient('数据交换服务', 'data-exchange-service', '2026/12/09 16:20'),
    serviceClient('文件服务', 'file-service', '2026/12/09 15:44'),
    serviceClient('身份同步服务', 'identity-sync-service', '2026/12/09 11:30'),
    serviceClient('审计归档服务', 'audit-archive-service', '2026/12/08 17:10'),
    serviceClient('监控告警服务', 'monitor-alert-service', '2026/12/08 16:26'),
    serviceClient('通知推送服务', 'notice-push-service', '2026/12/08 14:52'),
    serviceClient('短信网关服务', 'sms-gateway-service', '2026/12/08 11:18'),
    serviceClient('邮件发送服务', 'mail-delivery-service', '2026/12/07 17:36'),
    serviceClient('对象存储服务', 'object-storage-service', '2026/12/07 15:02'),
  ]
}