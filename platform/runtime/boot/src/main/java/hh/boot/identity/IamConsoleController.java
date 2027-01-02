package hh.boot.identity;

import hh.catalog.application.CatalogService;
import hh.directory.application.DirectoryService;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.StringJoiner;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * HH IAM 管理台（真实数据）：读取 DirectoryService（租户/组织/成员/任职）与 CatalogService（应用/资源目录），
 * 页面直接渲染自 hh-test PostgreSQL 中的真实记录；需管理员登录（会话 Cookie）后才能访问。
 */
@RestController
public class IamConsoleController {
    private static final MediaType HTML = MediaType.parseMediaType("text/html;charset=UTF-8");
    private final IamDirectoryConsole console;
    private final IamPortalSession sessions;

    public IamConsoleController(IamDirectoryConsole console, IamPortalSession sessions) {
        this.console = console;
        this.sessions = sessions;
    }

    @GetMapping("/console")
    public ResponseEntity<String> console(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken) {
        Optional<IamPortalSession.PortalSession> session = sessions.validate(sessionToken, Instant.now());
        if (session.isEmpty()) {
            return ResponseEntity.status(302).header(HttpHeaders.LOCATION, "/console/login").build();
        }
        if (!console.ready()) {
            return html(503, page("HH IAM 管理台", "<h1>HH IAM 管理台</h1><p>未就绪：" + esc(console.error()) + "</p>"));
        }
        IamPortalSession.PortalSession current = session.get();
        Instant now = Instant.now();
        StringBuilder b = new StringBuilder();
        b.append("<div class=\"nav\"><a href=\"/\">IAM 首页</a><a href=\"/console\">管理台</a>")
                .append("<span class=\"user\">当前登录：").append(esc(current.displayName())).append("（")
                .append(esc(current.principalId())).append("）</span>")
                .append("<form method=\"post\" action=\"/console/logout\" class=\"logout-form\">")
                .append("<button type=\"submit\" class=\"logout\">退出登录</button></form></div>")
                .append("<h1>HH IAM 管理台</h1>")
                .append("<p class=\"sub\">数据来自 hh-test PostgreSQL：DirectoryService（iam_org）与 CatalogService（iam_catalog），非原型示例数据。</p>");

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

        for (DirectoryService.TenantView tenant : tenants) {
            String tid = tenant.tenantId();
            List<DirectoryService.OrgView> orgs = console.orgs(tid);
            List<DirectoryService.MemberView> members = console.members(tid);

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
            }
            b.append("</div>");

            b.append("<div class=\"card\"><h2>成员与任职 · ").append(esc(tenant.name()))
                    .append("<span class=\"count\">").append(members.size()).append("</span></h2>");
            if (members.isEmpty()) {
                b.append("<p class=\"muted\">暂无成员</p>");
            } else {
                b.append("<table><thead><tr><th>成员标识</th><th>显示名</th><th>身份池</th><th>主体</th><th>状态</th><th>任职</th></tr></thead><tbody>");
                for (DirectoryService.MemberView m : members) {
                    List<DirectoryService.AssignmentView> assignments = console.assignments(tid, m.memberId(), now);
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
            b.append("</div>");
        }

        List<CatalogService.AppView> apps = console.apps();
        b.append("<div class=\"card\"><h2>应用接入与资源目录<span class=\"count\">").append(apps.size()).append("</span></h2>");
        if (apps.isEmpty()) {
            b.append("<p class=\"muted\">暂无应用</p>");
        } else {
            b.append("<table><thead><tr><th>应用标识</th><th>名称</th><th>归属人</th><th>租户</th><th>用户池</th><th>登录模式</th><th>启用</th><th>版本</th></tr></thead><tbody>");
            for (CatalogService.AppView a : apps) {
                b.append("<tr><td>").append(esc(a.appId())).append("</td><td>").append(esc(a.name()))
                        .append("</td><td>").append(esc(a.ownerId())).append("</td><td>").append(esc(a.tenantId()))
                        .append("</td><td>").append(esc(String.valueOf(a.pools()))).append("</td><td>")
                        .append(esc(a.mode())).append("</td><td>").append(a.enabled() ? "是" : "否")
                        .append("</td><td>").append(a.version()).append("</td></tr>");
            }
            b.append("</tbody></table>");
        }
        b.append("</div>");

        return html(200, page("HH IAM 管理台", b.toString()));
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
                + ".user{margin-left:auto;color:#5b6875;font-size:13px}.logout-form{display:inline;margin:0}"
                + ".logout{background:none;border:0;color:#1664ff;cursor:pointer;font-size:13px;padding:0}"
                + ".card{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:18px 22px;margin:0 0 16px;"
                + "box-shadow:0 1px 2px rgba(15,23,42,.04)}h2{font-size:16px;margin:0 0 10px;display:flex;align-items:center;gap:8px}"
                + ".count{background:#eef2ff;color:#3552d6;border-radius:10px;padding:1px 8px;font-size:12px;font-weight:500}"
                + "table{width:100%;border-collapse:collapse;font-size:13.5px}th,td{text-align:left;padding:7px 8px;"
                + "border-bottom:1px solid #eef1f5}th{color:#5b6875;font-weight:500;background:#fafbfc}"
                + ".tag{background:#e8f7ee;color:#157347;border-radius:6px;padding:1px 7px;font-size:12px}"
                + ".muted{color:#5b6875;font-size:13px}a{color:#1664ff;text-decoration:none}</style></head>"
                + "<body><main>" + body + "</main></body></html>";
    }

    private static String esc(String value) {
        if (value == null) {
            return "";
        }
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }
}
