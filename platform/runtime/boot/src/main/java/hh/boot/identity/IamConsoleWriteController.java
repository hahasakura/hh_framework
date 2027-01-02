package hh.boot.identity;

import hh.catalog.application.CatalogService;
import hh.credentials.application.Credentials;
import hh.directory.application.DirectoryService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Optional;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * IAM 管理台写操作入口（P03 目录 / P04 应用目录 / H03 成员凭据）：每次写操作都需要管理台登录会话 +
 * CSRF 令牌 + P07 DecisionService 授权决策通过；成功后 302 回 /console 并带操作结果提示。
 * 版本 CAS（directory_revision / 应用 version）由 DirectoryService 与 CatalogService 内部完成；
 * 每个写操作的结果（成功/拒绝）记录到 iam_audit.audit_event。
 */
@RestController
public class IamConsoleWriteController {
    private static final MediaType HTML = MediaType.parseMediaType("text/html;charset=UTF-8");
    private final IamDirectoryConsole console;
    private final IamPortalSession sessions;
    private final IamConsolePolicy policy;
    private final IamIdentity iam;
    private final IamAuditLog audit;

    public IamConsoleWriteController(IamDirectoryConsole console, IamPortalSession sessions, IamConsolePolicy policy,
                                     IamIdentity iam, IamAuditLog audit) {
        this.console = console;
        this.sessions = sessions;
        this.policy = policy;
        this.iam = iam;
        this.audit = audit;
    }

    @PostMapping("/console/orgs")
    public ResponseEntity<String> createOrg(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "tenantId", required = false) String tenantId,
            @RequestParam(value = "parentId", required = false) String parentId,
            @RequestParam(value = "name", required = false) String name) {
        Guard guard = guard(token, csrf, IamConsolePolicy.DIRECTORY_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String tid = trim(tenantId);
        String orgName = trim(name);
        return run(actor(guard), "directory.org.create", tid + "/" + orgName,
                () -> console.createOrg(tid, trim(parentId), orgName), "已创建部门：" + orgName);
    }

    @PostMapping("/console/members")
    public ResponseEntity<String> createMember(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "tenantId", required = false) String tenantId,
            @RequestParam(value = "poolId", required = false) String poolId,
            @RequestParam(value = "principalId", required = false) String principalId,
            @RequestParam(value = "displayName", required = false) String displayName,
            @RequestParam(value = "orgId", required = false) String orgId) {
        Guard guard = guard(token, csrf, IamConsolePolicy.DIRECTORY_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String tid = trim(tenantId);
        String principal = trim(principalId);
        String pool = trim(poolId).isBlank() ? "default" : trim(poolId);
        return run(actor(guard), "directory.member.create", tid + "/" + principal,
                () -> console.createMember(tid, pool, principal, trim(displayName), orgId),
                "已新增成员：" + trim(displayName));
    }

    @PostMapping("/console/assignments")
    public ResponseEntity<String> assign(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "tenantId", required = false) String tenantId,
            @RequestParam(value = "memberId", required = false) String memberId,
            @RequestParam(value = "orgId", required = false) String orgId,
            @RequestParam(value = "kind", required = false) String kind) {
        Guard guard = guard(token, csrf, IamConsolePolicy.DIRECTORY_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String tid = trim(tenantId);
        String mid = trim(memberId);
        String oid = trim(orgId);
        boolean primary = "PRIMARY".equalsIgnoreCase(trim(kind));
        return run(actor(guard), primary ? "directory.assignment.primary" : "directory.assignment.parttime",
                tid + "/" + mid + "@" + oid, () -> {
                    if (primary) {
                        console.assignPrimary(tid, mid, oid);
                    } else {
                        console.assignPartTime(tid, mid, oid);
                    }
                }, primary ? "已授予主职任职（PRIMARY）" : "已分配兼职任职（PART_TIME）");
    }

    @PostMapping("/console/members/transfer")
    public ResponseEntity<String> transferPrimary(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "tenantId", required = false) String tenantId,
            @RequestParam(value = "memberId", required = false) String memberId,
            @RequestParam(value = "orgId", required = false) String orgId) {
        Guard guard = guard(token, csrf, IamConsolePolicy.DIRECTORY_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String tid = trim(tenantId);
        String mid = trim(memberId);
        String oid = trim(orgId);
        return run(actor(guard), "directory.member.transfer", tid + "/" + mid + "->" + oid,
                () -> console.transferPrimary(tid, mid, oid), "已调整主职（关闭旧主职并开启新主职）");
    }

    @PostMapping("/console/members/dismiss")
    public ResponseEntity<String> dismissMember(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "tenantId", required = false) String tenantId,
            @RequestParam(value = "memberId", required = false) String memberId) {
        Guard guard = guard(token, csrf, IamConsolePolicy.DIRECTORY_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String tid = trim(tenantId);
        String mid = trim(memberId);
        return run(actor(guard), "directory.member.dismiss", tid + "/" + mid,
                () -> console.dismissMember(tid, mid), "已停用成员");
    }

    @PostMapping("/console/members/password")
    public ResponseEntity<String> setMemberPassword(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "tenantId", required = false) String tenantId,
            @RequestParam(value = "memberId", required = false) String memberId,
            @RequestParam(value = "password", required = false) String password) {
        Guard guard = guard(token, csrf, IamConsolePolicy.CREDENTIAL_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String actor = actor(guard);
        String tid = trim(tenantId);
        String mid = trim(memberId);
        String target = tid + "/" + mid;
        IamIdentity.PasswordChanged[] changed = new IamIdentity.PasswordChanged[1];
        ResponseEntity<String> failure = run(actor, "credential.member.set_password", target, () -> {
            changed[0] = iam.setPassword(tid, mid, password);
            Instant now = Instant.now();
            sessions.revokeAll(changed[0].poolId(), changed[0].principalId(), "PASSWORD_RESET", now);
            iam.revokePrincipalTokens(changed[0].poolId(), changed[0].principalId(), "PASSWORD_RESET", now);
        }, null);
        if (failure != null) {
            return failure;
        }
        String message = "已设置成员密码：" + changed[0].displayName() + "（主体 " + changed[0].principalId()
                + "，旧会话与令牌已吊销）";
        audit.record(actor, "credential.member.set_password", target, true,
                "principal=" + changed[0].principalId());
        return back(true, message);
    }

    @PostMapping("/console/apps")
    public ResponseEntity<String> createApp(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "tenantId", required = false) String tenantId,
            @RequestParam(value = "appId", required = false) String appId,
            @RequestParam(value = "name", required = false) String name,
            @RequestParam(value = "ownerId", required = false) String ownerId,
            @RequestParam(value = "poolId", required = false) String poolId) {
        Guard guard = guard(token, csrf, IamConsolePolicy.CATALOG_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String actor = actor(guard);
        String app = trim(appId);
        String owner = trim(ownerId).isBlank() ? "admin" : trim(ownerId);
        CatalogService.ImportResult[] result = new CatalogService.ImportResult[1];
        ResponseEntity<String> failure = run(actor, "catalog.app.create", app, () -> result[0] =
                console.createApp(app, trim(name), owner, trim(tenantId), poolId), null);
        if (failure != null) {
            return failure;
        }
        CatalogService.ImportResult imported = result[0];
        String message = "已登记应用：" + app + "（created=" + imported.created()
                + ", updated=" + imported.updated() + ", unchanged=" + imported.unchanged() + "）";
        audit.record(actor, "catalog.app.create", app, true, message);
        return back(true, message);
    }

    @PostMapping("/console/apps/toggle")
    public ResponseEntity<String> toggleApp(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "tenantId", required = false) String tenantId,
            @RequestParam(value = "appId", required = false) String appId,
            @RequestParam(value = "enable", required = false) String enable) {
        Guard guard = guard(token, csrf, IamConsolePolicy.CATALOG_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String app = trim(appId);
        boolean enabling = "true".equalsIgnoreCase(enable) || "1".equals(enable);
        return run(actor(guard), "catalog.app.toggle", app,
                () -> console.toggleApp(trim(tenantId), app, enabling),
                enabling ? "已启用应用：" + app : "已停用应用：" + app);
    }

    @PostMapping("/console/policies")
    public ResponseEntity<String> createPolicy(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "subjectId", required = false) String subjectId,
            @RequestParam(value = "actionId", required = false) String actionId) {
        Guard guard = guard(token, csrf, IamConsolePolicy.POLICY_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String subject = trim(subjectId);
        String action = trim(actionId);
        return run(actor(guard), "policy.create", subject + ":" + action,
                () -> policy.addMemberPolicy(subject, action),
                "已新增授权策略：" + subject + " → " + action);
    }

    @PostMapping("/console/policies/toggle")
    public ResponseEntity<String> togglePolicy(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String token,
            @RequestParam(value = "csrf", required = false) String csrf,
            @RequestParam(value = "policyId", required = false) String policyId,
            @RequestParam(value = "enable", required = false) String enable) {
        Guard guard = guard(token, csrf, IamConsolePolicy.POLICY_MANAGE);
        if (guard.error() != null) {
            return guard.error();
        }
        String id = trim(policyId);
        boolean enabling = "true".equalsIgnoreCase(enable) || "1".equals(enable);
        return run(actor(guard), "policy.toggle", id, () -> policy.toggle(id, enabling),
                enabling ? "已启用策略：" + id : "已停用策略：" + id);
    }

    // ---------- 校验与响应辅助 ----------

    private record Guard(ResponseEntity<String> error, IamPortalSession.PortalSession session) {
    }

    private static String actor(Guard guard) {
        return guard.session() == null ? "unknown" : guard.session().principalId();
    }

    private Guard guard(String token, String csrf, String action) {
        Optional<IamPortalSession.PortalSession> maybe = sessions.validate(token, Instant.now());
        if (maybe.isEmpty()) {
            return new Guard(ResponseEntity.status(302).header(HttpHeaders.LOCATION, "/console/login").build(), null);
        }
        if (token == null || csrf == null || !IamAuthController.csrfToken(token).equals(csrf)) {
            return new Guard(errorPage(403, "CSRF 校验失败，请刷新管理台页面后重试。"), null);
        }
        IamPortalSession.PortalSession session = maybe.get();
        var decision = policy.check(session.poolId() + "/" + session.principalId(), action, "org_root");
        if (!decision.allowed()) {
            return new Guard(errorPage(403, "无权限执行该操作（" + decision.reason() + "）。"), null);
        }
        return new Guard(null, session);
    }

    @FunctionalInterface
    private interface ResultAction {
        void run();
    }

    /** 执行写操作：成功且有提示时返回 302（okMessage 为 null 时由调用方拼装提示），失败返回带错误提示的 302。 */
    private ResponseEntity<String> run(String actor, String action, String target, ResultAction work,
                                       String okMessage) {
        try {
            work.run();
            if (okMessage == null) {
                return null;
            }
            audit.record(actor, action, target, true, okMessage);
            return back(true, okMessage);
        } catch (DirectoryService.DirectoryException failure) {
            String detail = failure.errorCode() + ": " + failure.getMessage();
            audit.record(actor, action, target, false, detail);
            return back(false, "操作失败（" + failure.errorCode() + "）：" + failure.getMessage());
        } catch (CatalogService.CatalogException failure) {
            String detail = failure.errorCode() + ": " + failure.getMessage();
            audit.record(actor, action, target, false, detail);
            return back(false, "操作失败（" + failure.errorCode() + "）：" + failure.getMessage());
        } catch (Credentials.CredentialsException failure) {
            String detail = failure.errorCode() + ": " + failure.getMessage();
            audit.record(actor, action, target, false, detail);
            return back(false, "操作失败（" + failure.errorCode() + "）：" + failure.getMessage());
        } catch (RuntimeException failure) {
            audit.record(actor, action, target, false, "error: " + failure.getMessage());
            return back(false, "操作失败：" + failure.getMessage());
        }
    }

    private static ResponseEntity<String> back(boolean ok, String message) {
        String location = "/console?msg=" + URLEncoder.encode(message, StandardCharsets.UTF_8) + (ok ? "&ok=1" : "");
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, location).build();
    }

    private static ResponseEntity<String> errorPage(int status, String message) {
        return ResponseEntity.status(status).contentType(HTML)
                .body("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>操作被拒绝</title></head>"
                        + "<body style=\"font-family:system-ui,sans-serif;padding:40px\"><h1>操作被拒绝</h1><p>"
                        + esc(message) + "</p><p><a href=\"/console\">返回 IAM 管理台</a></p></body></html>");
    }

    private static String trim(String value) {
        return value == null ? "" : value.trim();
    }

    private static String esc(String value) {
        if (value == null) {
            return "";
        }
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }
}
