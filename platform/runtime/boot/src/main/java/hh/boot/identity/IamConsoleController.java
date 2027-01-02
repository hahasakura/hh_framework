package hh.boot.identity;

import hh.catalog.application.CatalogService;
import hh.directory.application.DirectoryService;
import hh.policy.domain.DecisionService;
import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Optional;
import java.util.StringJoiner;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * HH IAM 管理台（真实数据）：读取 DirectoryService（租户/组织/成员/任职）与 CatalogService（应用/资源目录），
 * 页面直接渲染自 hh-test PostgreSQL 中的真实记录；需管理员登录（会话 Cookie）+ P07 授权决策通过，
 * 并提供组织、成员、任职、应用的写操作表单（提交到 IamConsoleWriteController）。
 */
@RestController
public class IamConsoleController {
    private static final MediaType HTML = MediaType.parseMediaType("text/html;charset=UTF-8");
    private static final DateTimeFormatter AUDIT_TIME = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")
            .withZone(ZoneId.of("Asia/Shanghai"));
    private final IamDirectoryConsole console;
    private final IamPortalSession sessions;
    private final IamConsolePolicy policy;
    private final IamAuditLog audit;
    private final IamMfaService mfa;
    private final IamMachineIdentity machine;
    private final IamGrantStore grants;

    public IamConsoleController(IamDirectoryConsole console, IamPortalSession sessions, IamConsolePolicy policy,
                                IamAuditLog audit, IamMfaService mfa, IamMachineIdentity machine, IamGrantStore grants) {
        this.console = console;
        this.sessions = sessions;
        this.policy = policy;
        this.audit = audit;
        this.mfa = mfa;
        this.machine = machine;
        this.grants = grants;
    }

    @GetMapping("/console")
    public ResponseEntity<String> console(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken,
            @RequestParam(value = "msg", required = false) String msg,
            @RequestParam(value = "ok", required = false) String okFlag) {
        Optional<IamPortalSession.PortalSession> session = sessions.validate(sessionToken, Instant.now());
        if (session.isEmpty()) {
            return ResponseEntity.status(302).header(HttpHeaders.LOCATION, "/console/login").build();
        }
        IamPortalSession.PortalSession current = session.get();
        var access = policy.check(current.poolId() + "/" + current.principalId(), IamConsolePolicy.ACCESS, "org_root");
        if (!access.allowed()) {
            return html(403, page("HH IAM 管理台",
                    "<h1>无权访问管理台</h1><p>授权决策拒绝：" + esc(access.reason()) + "</p>"));
        }
        if (!console.ready()) {
            return html(503, page("HH IAM 管理台", "<h1>HH IAM 管理台</h1><p>未就绪：" + esc(console.error()) + "</p>"));
        }
        String csrf = IamAuthController.csrfToken(sessionToken);
        Instant now = Instant.now();
        StringBuilder b = new StringBuilder();
        b.append("<div class=\"nav\"><a href=\"/\">IAM 首页</a><a href=\"/console\">管理台</a>")
                .append("<span class=\"user\">当前登录：").append(esc(current.displayName())).append("（")
                .append(esc(current.principalId())).append("）</span>")
                .append("<form method=\"post\" action=\"/console/logout\" class=\"row-form\">")
                .append("<button type=\"submit\" class=\"logout\">退出登录</button></form></div>")
                .append("<h1>HH IAM 管理台</h1>")
                .append("<p class=\"sub\">数据来自 hh-test PostgreSQL：DirectoryService（iam_org）、CatalogService（iam_catalog）、授权策略（iam_policy.policy_row）与操作审计（iam_audit.audit_event）；写操作经 P07 DecisionService 授权决策（console.access / directory:manage / catalog:manage / credential:manage / policy:manage）。</p>");
        if (msg != null && !msg.isBlank()) {
            b.append("<div class=\"flash ").append("1".equals(okFlag) ? "ok" : "err").append("\">")
                    .append(esc(msg)).append("</div>");
        }

        List<DirectoryService.TenantView> tenants = console.tenants();
        b.append("<div class=\"card\"><h2>租户（企业）<span class=\"count\">").append(tenants.size()).append("</span></h2>");
        if (tenants.isEmpty()) {
            b.append("<p class=\"muted\">暂无租户</p>");
        } else {
            b.append("<table><thead><tr><th>租户标识</th><th>名称</th><th>状态</th><th>版本</th><th>管理员主体</th><th>到期时间</th></tr></thead><tbody>");
            for (DirectoryService.TenantView t : tenants) {
                b.append("<tr><td>").append(esc(t.tenantId())).append("</td><td>").append(esc(t.name()))
                        .append("</td><td><span class=\"tag\">").append(esc(t.status())).append("</span></td><td>")
                        .append(t.version()).append("</td><td>").append(esc(t.adminSubject()))
                        .append("</td><td>").append(esc(String.valueOf(t.expiresAt()))).append("</td></tr>");
            }
            b.append("</tbody></table>");
        }
        b.append("</div>");

        String primaryTenantId = tenants.isEmpty() ? IamDirectoryConsole.DEMO_TENANT : tenants.get(0).tenantId();
        List<DirectoryService.MemberView> primaryMembers = null;
        List<DirectoryService.OrgView> primaryOrgs = null;
        for (DirectoryService.TenantView tenant : tenants) {
            String tid = tenant.tenantId();
            List<DirectoryService.OrgView> orgs = console.orgs(tid);
            List<DirectoryService.MemberView> members = console.members(tid);
            // 一次查回本租户全部生效任职，避免按成员逐个建连造成管理台页面响应随成员数线性变慢
            java.util.Map<String, List<DirectoryService.AssignmentView>> assignmentsByMember =
                    console.assignmentMap(tid, now);
            if (tid.equals(primaryTenantId)) {
                primaryMembers = members;
                primaryOrgs = orgs;
            }

            // ---------- 组织架构 + 新建部门 ----------
            b.append("<div class=\"card\"><h2>组织架构 · ").append(esc(tenant.name()))
                    .append("<span class=\"count\">").append(orgs.size()).append("</span></h2>");
            if (orgs.isEmpty()) {
                b.append("<p class=\"muted\">暂无组织</p>");
            } else {
                b.append("<table><thead><tr><th>组织标识</th><th>名称</th><th>上级</th><th>版本</th></tr></thead><tbody>");
                for (DirectoryService.OrgView o : orgs) {
                    b.append("<tr><td>").append(esc(o.orgId())).append("</td><td>").append(esc(o.name()))
                            .append("</td><td>").append(esc(o.parentId())).append("</td><td>").append(o.version())
                            .append("</td></tr>");
                }
                b.append("</tbody></table>");
                b.append("<form class=\"op-form\" method=\"post\" action=\"/console/orgs\">")
                        .append(hidden("csrf", csrf)).append(hidden("tenantId", tid))
                        .append("<span class=\"op-title\">新建部门</span>")
                        .append("<label>上级组织<select name=\"parentId\">").append(orgOptions(orgs)).append("</select></label>")
                        .append("<label>名称<input name=\"name\" required placeholder=\"例如：数据平台部\"></label>")
                        .append("<button type=\"submit\" class=\"small\">新建部门</button></form>");
            }
            b.append("</div>");

            // ---------- 成员与任职 ----------
            b.append("<div class=\"card\"><h2>成员与任职 · ").append(esc(tenant.name()))
                    .append("<span class=\"count\">").append(members.size()).append("</span></h2>");
            if (members.isEmpty()) {
                b.append("<p class=\"muted\">暂无成员</p>");
            } else {
                b.append("<table><thead><tr><th>成员标识</th><th>显示名</th><th>身份池</th><th>主体</th><th>状态</th><th>任职</th></tr></thead><tbody>");
                for (DirectoryService.MemberView m : members) {
                    List<DirectoryService.AssignmentView> assignments =
                            assignmentsByMember.getOrDefault(m.memberId(), List.of());
                    StringJoiner joiner = new StringJoiner("；");
                    for (DirectoryService.AssignmentView a : assignments) {
                        joiner.add(a.orgId() + " / " + a.kind());
                    }
                    b.append("<tr><td>").append(esc(m.memberId())).append("</td><td>").append(esc(m.displayName()))
                            .append("</td><td>").append(esc(m.poolId())).append("</td><td>")
                            .append(esc(m.principalId())).append("</td><td><span class=\"tag\">")
                            .append(esc(m.status())).append("</span></td><td>")
                            .append(esc(assignments.isEmpty() ? "-" : joiner.toString())).append("</td></tr>");
                }
                b.append("</tbody></table>");
            }
            b.append("<form class=\"op-form\" method=\"post\" action=\"/console/members\">")
                    .append(hidden("csrf", csrf)).append(hidden("tenantId", tid))
                    .append("<span class=\"op-title\">新增成员</span>")
                    .append("<label>身份池<input name=\"poolId\" value=\"default\" size=\"8\"></label>")
                    .append("<label>主体标识<input name=\"principalId\" required placeholder=\"例如：lisi\"></label>")
                    .append("<label>显示名<input name=\"displayName\" required placeholder=\"例如：李四\"></label>");
            if (!orgs.isEmpty()) {
                b.append("<label>初始主职<select name=\"orgId\">").append(orgOptions(orgs)).append("</select></label>");
            }
            b.append("<button type=\"submit\" class=\"small\">新增成员</button></form>");
            if (!orgs.isEmpty() && members.stream().anyMatch(m -> "ACTIVE".equals(m.status()))) {
                b.append("<form class=\"op-form\" method=\"post\" action=\"/console/assignments\">")
                        .append(hidden("csrf", csrf)).append(hidden("tenantId", tid))
                        .append("<span class=\"op-title\">授予任职</span>")
                        .append("<label>成员<select name=\"memberId\">").append(memberOptions(members)).append("</select></label>")
                        .append("<label>组织<select name=\"orgId\">").append(orgOptions(orgs)).append("</select></label>")
                        .append("<label>类型<select name=\"kind\"><option value=\"PART_TIME\">兼职 PART_TIME</option>"
                                + "<option value=\"PRIMARY\">主职 PRIMARY</option></select></label>")
                        .append("<button type=\"submit\" class=\"small\">授予任职</button></form>");
                b.append("<form class=\"op-form\" method=\"post\" action=\"/console/members/transfer\">")
                        .append(hidden("csrf", csrf)).append(hidden("tenantId", tid))
                        .append("<span class=\"op-title\">调整主职</span>")
                        .append("<label>成员<select name=\"memberId\">").append(memberOptions(members)).append("</select></label>")
                        .append("<label>新组织<select name=\"orgId\">").append(orgOptions(orgs)).append("</select></label>")
                        .append("<button type=\"submit\" class=\"small\">调整主职</button></form>");
                b.append("<form class=\"op-form\" method=\"post\" action=\"/console/members/dismiss\">")
                        .append(hidden("csrf", csrf)).append(hidden("tenantId", tid))
                        .append("<span class=\"op-title\">停用成员</span>")
                        .append("<label>成员<select name=\"memberId\">").append(memberOptions(members)).append("</select></label>")
                        .append("<button type=\"submit\" class=\"small danger\">停用成员</button></form>");
                b.append("<form class=\"op-form\" method=\"post\" action=\"/console/members/password\">")
                        .append(hidden("csrf", csrf)).append(hidden("tenantId", tid))
                        .append("<span class=\"op-title\">设置成员密码</span>")
                        .append("<label>成员<select name=\"memberId\">").append(memberOptions(members)).append("</select></label>")
                        .append("<label>新密码<input name=\"password\" type=\"password\" required minlength=\"12\" "
                                + "autocomplete=\"new-password\" placeholder=\"至少 12 位\"></label>")
                        .append("<button type=\"submit\" class=\"small\">设置密码</button></form>");
            }
            b.append("</div>");
        }

        // ---------- 应用目录 + 登记/启用/停用 ----------
        List<CatalogService.AppView> apps = console.apps();
        String appTenant = tenants.isEmpty() ? IamDirectoryConsole.DEMO_TENANT : tenants.get(0).tenantId();
        b.append("<div class=\"card\"><h2>应用接入与资源目录<span class=\"count\">").append(apps.size()).append("</span></h2>");
        if (apps.isEmpty()) {
            b.append("<p class=\"muted\">暂无应用</p>");
        } else {
            b.append("<table><thead><tr><th>应用标识</th><th>名称</th><th>归属人</th><th>租户</th><th>用户池</th><th>登录模式</th><th>启用</th><th>版本</th><th>操作</th></tr></thead><tbody>");
            for (CatalogService.AppView a : apps) {
                b.append("<tr><td>").append(esc(a.appId())).append("</td><td>").append(esc(a.name()))
                        .append("</td><td>").append(esc(a.ownerId())).append("</td><td>").append(esc(a.tenantId()))
                        .append("</td><td>").append(esc(String.valueOf(a.pools()))).append("</td><td>")
                        .append(esc(a.mode())).append("</td><td>").append(a.enabled() ? "是" : "否")
                        .append("</td><td>").append(a.version()).append("</td><td>")
                        .append("<form method=\"post\" action=\"/console/apps/toggle\" class=\"row-form\">")
                        .append(hidden("csrf", csrf)).append(hidden("tenantId", a.tenantId()))
                        .append(hidden("appId", a.appId())).append(hidden("enable", a.enabled() ? "false" : "true"))
                        .append("<button type=\"submit\" class=\"small").append(a.enabled() ? " danger" : "")
                        .append("\">").append(a.enabled() ? "停用" : "启用").append("</button></form>")
                        .append("</td></tr>");
            }
            b.append("</tbody></table>");
        }
        b.append("<form class=\"op-form\" method=\"post\" action=\"/console/apps\">")
                .append(hidden("csrf", csrf)).append(hidden("tenantId", appTenant))
                .append("<span class=\"op-title\">登记应用</span>")
                .append("<label>应用标识<input name=\"appId\" required placeholder=\"例如：billing-web\"></label>")
                .append("<label>名称<input name=\"name\" required placeholder=\"例如：计费中心\"></label>")
                .append("<label>归属人<input name=\"ownerId\" value=\"admin\" size=\"8\"></label>")
                .append("<label>用户池<input name=\"poolId\" value=\"default\" size=\"8\"></label>")
                .append("<button type=\"submit\" class=\"small\">登记应用</button></form>");
        b.append("</div>");

        // ---------- 角色与授权（P05 · iam_grants） ----------
        String grantTenant = primaryTenantId;
        if (primaryMembers == null) {
            primaryMembers = console.members(grantTenant);
        }
        if (primaryOrgs == null) {
            primaryOrgs = console.orgs(grantTenant);
        }
        List<DirectoryService.MemberView> grantMembers = primaryMembers;
        List<DirectoryService.OrgView> grantOrgs = primaryOrgs;
        List<IamGrantStore.RoleView> roles = grants.roles(grantTenant);
        List<IamGrantStore.GrantView> grantRows = grants.grants(grantTenant);
        b.append("<div class=\"card\"><h2>角色与授权（P05 · iam_grants）<span class=\"count\">").append(roles.size())
                .append(" 角色 / ").append(grantRows.size()).append(" 授权</span></h2>")
                .append("<p class=\"muted\">角色定义权限上限；授权批次按成员与组织授予权限子集并持久化（含有效期），成员生效权限可由 GET /v1/permissions/me 查询。</p>");
        if (!roles.isEmpty()) {
            b.append("<table><thead><tr><th>角色标识</th><th>名称</th><th>权限上限</th><th>启用</th><th>版本</th><th>操作</th></tr></thead><tbody>");
            for (IamGrantStore.RoleView role : roles) {
                b.append("<tr><td>").append(esc(role.roleId())).append("</td><td>").append(esc(role.name()))
                        .append("</td><td>").append(esc(String.join(" ", role.permissions()))).append("</td><td>")
                        .append(role.enabled() ? "是" : "否").append("</td><td>").append(role.version()).append("</td><td>")
                        .append("<form method=\"post\" action=\"/console/roles/toggle\" class=\"row-form\">")
                        .append(hidden("csrf", csrf)).append(hidden("tenantId", grantTenant))
                        .append(hidden("roleId", role.roleId())).append(hidden("enable", role.enabled() ? "false" : "true"))
                        .append("<button type=\"submit\" class=\"small").append(role.enabled() ? " danger" : "")
                        .append("\">").append(role.enabled() ? "停用" : "启用").append("</button></form></td></tr>");
            }
            b.append("</tbody></table>");
        }
        if (!grantRows.isEmpty()) {
            b.append("<table><thead><tr><th>编号</th><th>角色</th><th>成员</th><th>组织</th><th>权限</th><th>有效期（UTC+8）</th><th>状态</th><th>操作</th></tr></thead><tbody>");
            for (IamGrantStore.GrantView grant : grantRows) {
                b.append("<tr><td>").append(grant.id()).append("</td><td>").append(esc(grant.roleId()))
                        .append("</td><td>").append(esc(grant.memberId())).append("</td><td>").append(esc(grant.orgId()))
                        .append("</td><td>").append(esc(String.join(" ", grant.permissions()))).append("</td><td>")
                        .append(AUDIT_TIME.format(grant.startsAt())).append(" ~ ").append(AUDIT_TIME.format(grant.endsAt()))
                        .append("</td><td><span class=\"tag\">").append(esc(grant.status())).append("</span></td><td>");
                if ("ACTIVE".equals(grant.status())) {
                    b.append("<form method=\"post\" action=\"/console/grants/revoke\" class=\"row-form\">")
                            .append(hidden("csrf", csrf)).append(hidden("tenantId", grantTenant))
                            .append(hidden("grantId", String.valueOf(grant.id())))
                            .append("<button type=\"submit\" class=\"small danger\">撤销</button></form>");
                } else {
                    b.append("<span class=\"muted\">-</span>");
                }
                b.append("</td></tr>");
            }
            b.append("</tbody></table>");
        }
        b.append("<form class=\"op-form\" method=\"post\" action=\"/console/roles\">")
                .append(hidden("csrf", csrf)).append(hidden("tenantId", grantTenant))
                .append("<span class=\"op-title\">新建角色</span>")
                .append("<label>角色标识<input name=\"roleId\" required placeholder=\"例如：order-operator\"></label>")
                .append("<label>名称<input name=\"name\" required placeholder=\"例如：订单运营\"></label>")
                .append("<label>权限上限<input name=\"permissions\" required placeholder=\"order:read order:write\" size=\"24\"></label>")
                .append("<button type=\"submit\" class=\"small\">新建角色</button></form>");
        b.append("<form class=\"op-form\" method=\"post\" action=\"/console/grants\">")
                .append(hidden("csrf", csrf)).append(hidden("tenantId", grantTenant))
                .append("<span class=\"op-title\">授予角色</span>")
                .append("<label>角色<select name=\"roleId\">");
        for (IamGrantStore.RoleView role : roles) {
            if (role.enabled()) {
                b.append("<option value=\"").append(esc(role.roleId())).append("\">").append(esc(role.name()))
                        .append("（").append(esc(role.roleId())).append("）</option>");
            }
        }
        b.append("</select></label>")
                .append("<label>成员<select name=\"memberId\">").append(memberOptions(grantMembers)).append("</select></label>")
                .append("<label>组织<select name=\"orgId\">").append(orgOptions(grantOrgs)).append("</select></label>")
                .append("<label>权限（留空=角色全部）<input name=\"permissions\" size=\"18\" placeholder=\"可缩小权限\"></label>")
                .append("<label>有效期(天)<input name=\"days\" type=\"number\" value=\"365\" min=\"1\" max=\"3650\" style=\"width:80px\"></label>")
                .append("<button type=\"submit\" class=\"small\">授予角色</button></form>");
        b.append("</div>");

        // ---------- 多因素认证（MFA · TOTP） ----------
        String mfaTenant = primaryTenantId;
        List<DirectoryService.MemberView> mfaMembers = primaryMembers;
        java.util.Map<String, String> mfaStatuses = mfa.statuses();
        b.append("<div class=\"card\"><h2>多因素认证（MFA · TOTP）<span class=\"count\">").append(mfaMembers.size())
                .append("</span></h2><p class=\"muted\">成员启用 TOTP 后，管理台登录、BFF 登录与 OIDC 授权表单均需输入 6 位动态验证码（±1 时间窗，连续失败 5 次锁定 5 分钟）。</p>");
        if (mfaMembers.isEmpty()) {
            b.append("<p class=\"muted\">暂无成员</p>");
        } else {
            b.append("<table><thead><tr><th>成员</th><th>主体</th><th>MFA 状态</th></tr></thead><tbody>");
            for (DirectoryService.MemberView m : mfaMembers) {
                String status = "ACTIVE".equals(m.status())
                        ? mfaStatuses.getOrDefault(m.poolId() + "/" + m.principalId(), "NONE") : "DISABLED";
                b.append("<tr><td>").append(esc(m.displayName())).append("</td><td>")
                        .append(esc(m.poolId())).append("/").append(esc(m.principalId()))
                        .append("</td><td><span class=\"tag\">").append(esc(status)).append("</span></td></tr>");
            }
            b.append("</tbody></table>");
            b.append("<form class=\"op-form\" method=\"post\" action=\"/console/mfa/enroll\">")
                    .append(hidden("csrf", csrf)).append(hidden("tenantId", mfaTenant))
                    .append("<span class=\"op-title\">生成 MFA 绑定密钥</span>")
                    .append("<label>成员<select name=\"memberId\">").append(memberOptions(mfaMembers)).append("</select></label>")
                    .append("<button type=\"submit\" class=\"small\">生成绑定密钥</button></form>");
            b.append("<form class=\"op-form\" method=\"post\" action=\"/console/mfa/confirm\">")
                    .append(hidden("csrf", csrf)).append(hidden("tenantId", mfaTenant))
                    .append("<span class=\"op-title\">确认 MFA 绑定</span>")
                    .append("<label>成员<select name=\"memberId\">").append(memberOptions(mfaMembers)).append("</select></label>")
                    .append("<label>动态码<input name=\"code\" required pattern=\"\\d{6}\" maxlength=\"6\" placeholder=\"6 位数字\"></label>")
                    .append("<button type=\"submit\" class=\"small\">确认绑定</button></form>");
            b.append("<form class=\"op-form\" method=\"post\" action=\"/console/mfa/disable\">")
                    .append(hidden("csrf", csrf)).append(hidden("tenantId", mfaTenant))
                    .append("<span class=\"op-title\">停用 MFA</span>")
                    .append("<label>成员<select name=\"memberId\">").append(memberOptions(mfaMembers)).append("</select></label>")
                    .append("<button type=\"submit\" class=\"small danger\">停用 MFA</button></form>");
        }
        b.append("</div>");

        // ---------- 机器身份（H10 · client_credentials） ----------
        List<IamMachineIdentity.MachineView> machines = machine.list();
        b.append("<div class=\"card\"><h2>机器身份（H10 · client_credentials）<span class=\"count\">")
                .append(machines.size()).append("</span></h2>")
                .append("<p class=\"muted\">机器客户端使用 client_credentials 向 POST /oauth2/token 换取 RS256 访问令牌（有效期 10 分钟），密钥仅保存加盐摘要。</p>");
        if (machines.isEmpty()) {
            b.append("<p class=\"muted\">暂无机器客户端</p>");
        } else {
            b.append("<table><thead><tr><th>客户端标识</th><th>名称</th><th>作用域</th><th>受众</th><th>启用</th><th>版本</th><th>操作</th></tr></thead><tbody>");
            for (IamMachineIdentity.MachineView mc : machines) {
                b.append("<tr><td>").append(esc(mc.clientId())).append("</td><td>").append(esc(mc.name()))
                        .append("</td><td>").append(esc(String.join(" ", mc.scopes()))).append("</td><td>")
                        .append(esc(String.join(",", mc.audiences()))).append("</td><td>")
                        .append(mc.enabled() ? "是" : "否").append("</td><td>").append(mc.version()).append("</td><td>")
                        .append("<form method=\"post\" action=\"/console/machines/toggle\" class=\"row-form\">")
                        .append(hidden("csrf", csrf)).append(hidden("clientId", mc.clientId()))
                        .append(hidden("enable", mc.enabled() ? "false" : "true"))
                        .append("<button type=\"submit\" class=\"small").append(mc.enabled() ? " danger" : "")
                        .append("\">").append(mc.enabled() ? "停用" : "启用").append("</button></form> ")
                        .append("<form method=\"post\" action=\"/console/machines/rotate\" class=\"row-form\">")
                        .append(hidden("csrf", csrf)).append(hidden("clientId", mc.clientId()))
                        .append("<button type=\"submit\" class=\"small\">轮换密钥</button></form>")
                        .append("</td></tr>");
            }
            b.append("</tbody></table>");
        }
        b.append("<form class=\"op-form\" method=\"post\" action=\"/console/machines\">")
                .append(hidden("csrf", csrf))
                .append("<span class=\"op-title\">登记机器客户端</span>")
                .append("<label>客户端标识<input name=\"clientId\" required placeholder=\"例如：billing-job\"></label>")
                .append("<label>名称<input name=\"name\" required placeholder=\"例如：计费任务\"></label>")
                .append("<label>作用域<input name=\"scopes\" value=\"read:orders\" size=\"16\"></label>")
                .append("<label>受众<input name=\"audiences\" value=\"https://api.hahasakura.com\" size=\"24\"></label>")
                .append("<button type=\"submit\" class=\"small\">登记机器客户端</button></form>");
        b.append("</div>");

        // ---------- 授权策略（P07，持久化 iam_policy.policy_row） ----------
        List<DecisionService.PolicyRow> policies = policy.list();
        String policyTenant = primaryTenantId;
        List<DirectoryService.MemberView> policyMembers = primaryMembers;
        b.append("<div class=\"card\"><h2>授权策略（P07 · iam_policy.policy_row）<span class=\"count\">")
                .append(policies.size()).append("</span></h2>")
                .append("<p class=\"muted\">策略持久化在 PostgreSQL（TENANT_ALL 范围、含起不含止）；内置管理员策略不可停用；变更后即时重载决策引擎。</p>");
        if (policies.isEmpty()) {
            b.append("<p class=\"muted\">暂无授权策略</p>");
        } else {
            b.append("<table><thead><tr><th>策略标识</th><th>主体</th><th>资源</th><th>动作</th><th>范围</th><th>有效期（UTC+8）</th><th>修订</th><th>启用</th><th>操作</th></tr></thead><tbody>");
            for (DecisionService.PolicyRow row : policies) {
                b.append("<tr><td>").append(esc(row.policyId())).append("</td><td>").append(esc(row.subjectKind()))
                        .append(" / ").append(esc(row.subjectId())).append("</td><td>").append(esc(row.resourceId()))
                        .append("</td><td>").append(esc(row.actionId())).append("</td><td>").append(esc(row.kind().name()))
                        .append("</td><td>").append(AUDIT_TIME.format(row.startsAt())).append(" ~ ")
                        .append(AUDIT_TIME.format(row.endsAt())).append("</td><td>").append(row.revision())
                        .append("</td><td>").append(row.enabled() ? "是" : "否").append("</td><td>");
                if (policy.isBuiltinAdminPolicy(row.policyId())) {
                    b.append("<span class=\"muted\">内置</span>");
                } else {
                    b.append("<form method=\"post\" action=\"/console/policies/toggle\" class=\"row-form\">")
                            .append(hidden("csrf", csrf)).append(hidden("policyId", row.policyId()))
                            .append(hidden("enable", row.enabled() ? "false" : "true"))
                            .append("<button type=\"submit\" class=\"small").append(row.enabled() ? " danger" : "")
                            .append("\">").append(row.enabled() ? "停用" : "启用").append("</button></form>");
                }
                b.append("</td></tr>");
            }
            b.append("</tbody></table>");
        }
        b.append("<form class=\"op-form\" method=\"post\" action=\"/console/policies\">")
                .append(hidden("csrf", csrf))
                .append("<span class=\"op-title\">新增授权策略</span>")
                .append("<label>成员主体<select name=\"subjectId\">").append(memberSubjectOptions(policyMembers)).append("</select></label>")
                .append("<label>动作<select name=\"actionId\">")
                .append("<option value=\"console.access\">console.access（访问管理台）</option>")
                .append("<option value=\"directory:manage\">directory:manage（目录管理）</option>")
                .append("<option value=\"catalog:manage\">catalog:manage（应用目录管理）</option>")
                .append("<option value=\"credential:manage\">credential:manage（成员凭据管理）</option>")
                .append("<option value=\"policy:manage\">policy:manage（策略管理）</option>")
                .append("<option value=\"mfa:manage\">mfa:manage（多因素认证管理）</option>")
                .append("<option value=\"machine:manage\">machine:manage（机器身份管理）</option>")
                .append("<option value=\"grant:manage\">grant:manage（角色与授权管理）</option>")
                .append("</select></label>")
                .append("<button type=\"submit\" class=\"small\">新增策略</button></form>");
        b.append("</div>");

        // ---------- 操作审计（iam_audit.audit_event，最近 50 条） ----------
        List<IamAuditLog.Event> events = audit.recent(50);
        b.append("<div class=\"card\"><h2>操作审计（最近 50 条）<span class=\"count\">").append(events.size()).append("</span></h2>");
        if (events.isEmpty()) {
            b.append("<p class=\"muted\">暂无审计记录</p>");
        } else {
            b.append("<table><thead><tr><th>时间（UTC+8）</th><th>操作者</th><th>动作</th><th>对象</th><th>结果</th><th>详情</th></tr></thead><tbody>");
            for (IamAuditLog.Event event : events) {
                b.append("<tr><td>").append(event.occurredAt() == null ? "-" : AUDIT_TIME.format(event.occurredAt()))
                        .append("</td><td>").append(esc(event.actor())).append("</td><td>").append(esc(event.action()))
                        .append("</td><td>").append(esc(event.target())).append("</td><td><span class=\"tag\">")
                        .append(esc(event.outcome())).append("</span></td><td>").append(esc(event.detail()))
                        .append("</td></tr>");
            }
            b.append("</tbody></table>");
        }
        b.append("</div>");

        return html(200, page("HH IAM 管理台", b.toString()));
    }

    private static String hidden(String name, String value) {
        return "<input type=\"hidden\" name=\"" + name + "\" value=\"" + esc(value) + "\">";
    }

    private static String orgOptions(List<DirectoryService.OrgView> orgs) {
        StringBuilder options = new StringBuilder();
        for (DirectoryService.OrgView org : orgs) {
            options.append("<option value=\"").append(esc(org.orgId())).append("\">")
                    .append(esc(org.name())).append("（").append(esc(org.orgId())).append("）</option>");
        }
        return options.toString();
    }

    private static String memberOptions(List<DirectoryService.MemberView> members) {
        StringBuilder options = new StringBuilder();
        for (DirectoryService.MemberView member : members) {
            if (!"ACTIVE".equals(member.status())) {
                continue;
            }
            options.append("<option value=\"").append(esc(member.memberId())).append("\">")
                    .append(esc(member.displayName())).append("（").append(esc(member.principalId())).append("）</option>");
        }
        return options.toString();
    }

    private static String memberSubjectOptions(List<DirectoryService.MemberView> members) {
        StringBuilder options = new StringBuilder();
        for (DirectoryService.MemberView member : members) {
            if (!"ACTIVE".equals(member.status())) {
                continue;
            }
            String subject = member.poolId() + "/" + member.principalId();
            options.append("<option value=\"").append(esc(subject)).append("\">")
                    .append(esc(member.displayName())).append("（").append(esc(subject)).append("）</option>");
        }
        return options.toString();
    }

    private static ResponseEntity<String> html(int status, String body) {
        return ResponseEntity.status(status).contentType(HTML).body(body);
    }

    private static String page(String title, String body) {
        return "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                + "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>" + esc(title) + "</title>"
                + "<style>body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;background:#f3f5f8;color:#16202c;"
                + "margin:0;padding:32px 16px}main{max-width:1080px;margin:0 auto}h1{font-size:24px;margin:0 0 6px}"
                + ".sub{color:#5b6875;margin:0 0 20px}.nav{display:flex;gap:18px;align-items:center;margin:0 0 18px;font-size:14px}"
                + ".user{margin-left:auto;color:#5b6875;font-size:13px}.row-form{display:inline;margin:0}"
                + ".logout{background:none;border:0;color:#1664ff;cursor:pointer;font-size:13px;padding:0}"
                + ".card{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:18px 22px;margin:0 0 16px;"
                + "box-shadow:0 1px 2px rgba(15,23,42,.04)}h2{font-size:16px;margin:0 0 10px;display:flex;align-items:center;gap:8px}"
                + ".count{background:#eef2ff;color:#3552d6;border-radius:10px;padding:1px 8px;font-size:12px;font-weight:500}"
                + "table{width:100%;border-collapse:collapse;font-size:13.5px}th,td{text-align:left;padding:7px 8px;"
                + "border-bottom:1px solid #eef1f5}th{color:#5b6875;font-weight:500;background:#fafbfc}"
                + ".tag{background:#e8f7ee;color:#157347;border-radius:6px;padding:1px 7px;font-size:12px}"
                + ".muted{color:#5b6875;font-size:13px}a{color:#1664ff;text-decoration:none}"
                + ".flash{padding:10px 14px;border-radius:8px;margin:0 0 16px;font-size:13.5px}"
                + ".flash.ok{background:#e8f7ee;color:#157347;border:1px solid #b7e4c7}"
                + ".flash.err{background:#fef2f2;color:#b91c1c;border:1px solid #fecaca}"
                + ".op-form{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end;margin:14px 0 0;padding-top:12px;"
                + "border-top:1px dashed #e2e8f0;font-size:13px}.op-form label{display:flex;flex-direction:column;gap:4px;"
                + "color:#5b6875}.op-form input,.op-form select{padding:6px 8px;border:1px solid #cbd5e1;border-radius:6px;"
                + "font-size:13px}.op-title{font-weight:600;color:#16202c;align-self:center}"
                + "button.small{background:#eef2ff;color:#3552d6;border:0;border-radius:5px;padding:6px 10px;"
                + "font-size:12.5px;cursor:pointer}button.small.danger{background:#fef2f2;color:#b91c1c}"
                + "</style></head><body><main>" + body + "</main></body></html>";
    }

    private static String esc(String value) {
        if (value == null) {
            return "";
        }
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }
}
