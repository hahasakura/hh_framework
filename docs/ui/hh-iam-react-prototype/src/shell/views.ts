import { lazy, type ComponentType, type LazyExoticComponent } from 'react'

/**
 * 把具名导出包成 React.lazy。每个动态 import 都会被构建器拆成独立 chunk，
 * 进入对应路由时才加载；新增页面时在这里登记，scripts/verify-routes.mjs 会校验覆盖率。
 */
function view<T extends Record<string, unknown>>(load: () => Promise<T>, name: keyof T & string) {
  return lazy(async () => ({ default: (await load())[name] as unknown as ComponentType }))
}

export const views: Record<string, LazyExoticComponent<ComponentType>> = {
  '/': view(() => import('../pages/WelcomePage'), 'WelcomePage'),
  '/welcome': view(() => import('../pages/IamOverview'), 'IamOverview'),
  '/identity.online': view(() => import('../pages/IdentityAdminPages'), 'OnlineUsers'),
  '/system.platform': view(() => import('../pages/PlatformManagement'), 'PlatformManagement'),
  '/login': view(() => import('../pages/SecurityPages'), 'Login'),
  '/demo': view(() => import('../pages/SecurityPages'), 'Demo'),
  '/switch': view(() => import('../pages/AccountSecurityPage'), 'Switcher'),
  '/activate': view(() => import('../pages/MfaSettings'), 'Activation'),
  '/identity.tenants.detail': view(() => import('../pages/DirectoryPages'), 'Tenants'),
    '/identity.org.detail': view(() => import('../pages/DirectoryPages'), 'Directory'),
  '/identity.tenants.list': view(() => import('../pages/DirectoryPages'), 'Tenants'),
  '/identity.members.list': view(() => import('../pages/IdentityAdminPages'), 'UserManagement'),
  '/identity.org.tree': view(() => import('../pages/DirectoryPages'), 'Directory'),
  '/access.roles': view(() => import('../pages/roles/RolesPage'), 'RolesPage'),
  '/access.diagnostics': view(() => import('../pages/roles/PermissionsDiagnostics'), 'Diagnostics'),
  '/system.mine': view(() => import('../pages/MyPermissions'), 'MyPermissions'),
  '/appsec.apps': view(() => import('../pages/ApplicationsPage'), 'ApplicationsPage'),
  '/access.resources': view(() => import('../pages/ApiResourcesPage'), 'Resources'),
  '/appsec.audit': view(() => import('../pages/DirectoryPages'), 'Audit'),
  '/workflow/applied': view(() => import('../pages/GovernancePages'), 'Workflow'),
  '/workflow/todo': view(() => import('../pages/GovernancePages'), 'Workflow'),
  '/workflow/cc': view(() => import('../pages/approval/WorkflowCc'), 'WorkflowCc'),
  '/workflow/monitor': view(() => import('../pages/approval/WorkflowMonitorForms'), 'WorkflowMonitor'),
  '/workflow/forms': view(() => import('../pages/approval/WorkflowMonitorForms'), 'WorkflowForms'),
  '/workflow/design': view(() => import('../pages/GovernancePages'), 'Definitions'),
  '/workflow/definitions': view(() => import('../pages/GovernancePages'), 'Definitions'),
  '/workflow/tickets': view(() => import('../pages/approval/WorkflowTicketsGuide'), 'WorkflowTickets'),
  '/workflow/guide': view(() => import('../pages/approval/WorkflowTicketsGuide'), 'WorkflowGuide'),
  '/workflow/channels': view(() => import('../pages/approval/WorkflowConsolePages'), 'WorkflowChannels'),
  '/workflow/bindings': view(() => import('../pages/approval/WorkflowConsolePages'), 'WorkflowBindings'),
  '/workflow/apps': view(() => import('../pages/approval/WorkflowConsolePages'), 'WorkflowApps'),
  '/workflow/events': view(() => import('../pages/approval/WorkflowConsolePages'), 'WorkflowEvents'),
  '/workflow/mine': view(() => import('../pages/approval/ApprovalCenter'), 'ApprovalCenter'),
  '/system.parameters': view(() => import('../pages/services/Settings'), 'Settings'),
  '/system.serviceAccounts': view(() => import('../pages/ApplicationsPage'), 'ApplicationsPage'),
  '/manage/tenants': view(() => import('../pages/DirectoryPages'), 'Tenants'),
  '/manage/directory': view(() => import('../pages/DirectoryPages'), 'Directory'),
  '/manage/apps': view(() => import('../pages/ApplicationsPage'), 'ApplicationsPage'),
  '/manage/resources': view(() => import('../pages/ApiResourcesPage'), 'Resources'),
  '/manage/roles': view(() => import('../pages/roles/RolesPage'), 'RolesPage'),
  '/me/permissions': view(() => import('../pages/roles/PermissionsDiagnostics'), 'Permissions'),
  '/manage/diagnostics': view(() => import('../pages/roles/PermissionsDiagnostics'), 'Diagnostics'),
  '/audit': view(() => import('../pages/DirectoryPages'), 'Audit'),
  '/data/dictionaries': view(() => import('../pages/services/Dictionaries'), 'Dictionaries'),
  '/data/settings': view(() => import('../pages/services/Settings'), 'Settings'),
  '/files': view(() => import('../pages/services/Files'), 'Files'),
  '/operations/jobs': view(() => import('../pages/services/Jobs'), 'Jobs'),
  '/exchange/exports': view(() => import('../pages/services/Exchange'), 'Exchange'),
  '/exchange/imports': view(() => import('../pages/services/Exchange'), 'Exchange'),
  '/messages/templates': view(() => import('../pages/ChannelsPage'), 'Templates'),
  '/messages/inbox': view(() => import('../pages/ChannelsPage'), 'Inbox'),
  '/messages/channels': view(() => import('../pages/MessageChannels'), 'MessageChannels'),
  '/versions': view(() => import('../pages/Versions'), 'Versions'),
  '/versions/detail': view(() => import('../pages/Versions'), 'Versions'),
  '/versions/upgrades': view(() => import('../pages/Versions'), 'Versions'),
  '/studio/topology': view(() => import('../pages/Versions'), 'Studio'),
  '/studio/certificates': view(() => import('../pages/Versions'), 'Studio'),
  '/studio/releases': view(() => import('../pages/Versions'), 'Studio'),
}

/** 非 IAM 站点中由 SitePage 兜底渲染的独立页面（消息中心、实时网关），同样按需加载 */
export const siteViews: Record<string, LazyExoticComponent<ComponentType>> = {
  '/messages/operations': view(() => import('../pages/MessageOpsPages'), 'MessageOperations'),
  '/messages/test': view(() => import('../pages/MessageOpsPages'), 'MessageTest'),
  '/messages/codes': view(() => import('../pages/MessageOpsPages'), 'MessageCodes'),
  '/messages/dead': view(() => import('../pages/MessageOpsPages'), 'MessageDeadLetters'),
  '/messages/guide': view(() => import('../pages/MessageOpsPages'), 'MessageGuide'),
  '/gateway/overview': view(() => import('../pages/gateway/GatewayOverview'), 'GatewayOverview'),
  '/gateway/cluster': view(() => import('../pages/gateway/GatewayCluster'), 'GatewayCluster'),
  '/gateway/alerts': view(() => import('../pages/gateway/GatewayConsolePages'), 'GatewayAlerts'),
  '/gateway/connections': view(() => import('../pages/gateway/GatewayConsolePages'), 'GatewayConnections'),
  '/gateway/messages': view(() => import('../pages/gateway/GatewayConsolePages'), 'GatewayMessages'),
  '/gateway/connection-history': view(
    () => import('../pages/gateway/GatewayConsolePages'),
    'GatewayConnectionHistory',
  ),
  '/gateway/dead': view(() => import('../pages/gateway/GatewayConsolePages'), 'GatewayDeadLetters'),
  '/gateway/directory': view(() => import('../pages/gateway/GatewayConsolePages'), 'GatewayDirectory'),
  '/gateway/policy': view(() => import('../pages/gateway/GatewayConsolePages'), 'GatewayPolicy'),
  '/gateway/trace': view(() => import('../pages/gateway/GatewayTrace'), 'GatewayTrace'),
  '/gateway/diagnose': view(() => import('../pages/gateway/GatewayDiagnose'), 'GatewayDiagnose'),
}

export const iamView = view(() => import('../pages/IamPage'), 'IamPage')
export const siteView = view(() => import('../pages/SitePage'), 'SitePage')
export const openPlatformView = view(() => import('../pages/OpenPlatformPages'), 'OpenPlatformPage')