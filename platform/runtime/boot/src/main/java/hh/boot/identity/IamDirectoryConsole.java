package hh.boot.identity;

import hh.catalog.application.CatalogService;
import hh.directory.application.DirectoryService;
import hh.directory.domain.Membership;
import hh.directory.domain.TenantLifecycle;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * IAM 目录与应用目录装配：把 P03 DirectoryService（租户/组织/成员/任职）与 P04 CatalogService（应用/资源目录）
 * 接到 hh-server 的管理台页面，数据落 hh-test PostgreSQL（iam_org / iam_catalog 两个 schema）。
 *
 * <p>启动时若库中没有演示数据，则初始化一个演示租户「默认企业」、两个部门、两名成员（admin / zhangsan）
 * 与两个应用（sandbox-web / iam-console）。目录写操作的版本号来自 iam_org.directory_revision。</p>
 */
@Component
public class IamDirectoryConsole {
    private static final Logger log = LoggerFactory.getLogger(IamDirectoryConsole.class);

    public static final String SCHEMA_ORG = "iam_org";
    public static final String SCHEMA_CATALOG = "iam_catalog";
    public static final String DEMO_TENANT = "t1";
    public static final String DEMO_TENANT_NAME = "默认企业";
    private static final String ROOT_ORG = "org_root";

    private boolean ready;
    private String error;
    private String jdbcUrl;
    private String dbUser;
    private String dbPassword;
    private DirectoryService directory;
    private CatalogService catalog;

    public IamDirectoryConsole(@Value("${hh.database.url:}") String databaseUrl) {
        try {
            String[] db = IamIdentity.parseDatabaseUrl(databaseUrl);
            if (db == null) {
                error = "HH_DATABASE_URL 未配置";
                return;
            }
            jdbcUrl = db[0];
            dbUser = db[1];
            dbPassword = db[2];
            directory = DirectoryService.of(jdbcUrl, dbUser, dbPassword, SCHEMA_ORG,
                    (tenantId, now) -> new DirectoryService.RestoreEligibility(true, true, true, "console"));
            catalog = CatalogService.of(jdbcUrl, dbUser, dbPassword, SCHEMA_CATALOG);
            seedDemo();
            ready = true;
            log.info("IAM 目录装配就绪：租户={} 组织={} 成员={} 应用={}",
                    tenants().size(), orgs(DEMO_TENANT).size(), members(DEMO_TENANT).size(), apps().size());
        } catch (RuntimeException | Error failure) {
            error = failure.getClass().getSimpleName() + ": " + failure.getMessage();
            log.warn("IAM 目录装配未启用：{}", error);
        }
    }

    public boolean ready() {
        return ready;
    }

    public String error() {
        return error;
    }

    public List<DirectoryService.TenantView> tenants() {
        return directory.listTenants();
    }

    public List<DirectoryService.OrgView> orgs(String tenantId) {
        return directory.listOrgs(tenantId);
    }

    public List<DirectoryService.MemberView> members(String tenantId) {
        return directory.listMembers(tenantId);
    }

    public List<DirectoryService.AssignmentView> assignments(String tenantId, String memberId, Instant at) {
        return directory.assignmentsAt(tenantId, memberId, at);
    }

    /**
     * 单次查询取回租户在指定时间生效的全部任职，按成员分组；用于管理台渲染成员任职列，
     * 避免按成员逐个建立数据库连接（成员多时管理台页面响应会线性变慢）。
     */
    public java.util.Map<String, List<DirectoryService.AssignmentView>> assignmentMap(String tenantId, Instant at) {
        java.util.Map<String, List<DirectoryService.AssignmentView>> result = new java.util.LinkedHashMap<>();
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT assignment_id, member_id, org_id, kind, valid_from, valid_until FROM \""
                             + SCHEMA_ORG + "\".assignment WHERE tenant_id = ? "
                             + "ORDER BY valid_from, kind DESC, assignment_id")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    Instant from = rs.getTimestamp("valid_from").toInstant();
                    java.sql.Timestamp untilTs = rs.getTimestamp("valid_until");
                    Instant until = untilTs == null ? null : untilTs.toInstant();
                    if (at.isBefore(from) || (until != null && !at.isBefore(until))) {
                        continue; // 仅展示当前生效的任职区间（from <= at < until）
                    }
                    String memberId = rs.getString("member_id");
                    result.computeIfAbsent(memberId, ignored -> new java.util.ArrayList<>())
                            .add(new DirectoryService.AssignmentView(rs.getString("assignment_id"), tenantId, memberId,
                                    rs.getString("org_id"), rs.getString("kind"), from, until));
                }
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("assignment query failed", failure);
        }
        return result;
    }

    public List<CatalogService.AppView> apps() {
        return catalog.listApps(CatalogService.Caller.with("console-viewer", DEMO_TENANT,
                "catalog:manage", "resource:view"));
    }

    private void seedDemo() {
        Instant now = Instant.now();
        DirectoryService.Caller platform = DirectoryService.Caller.platform("console-seed", "tenant:manage");
        if (directory.listTenants().isEmpty()) {
            directory.changeTenant(new DirectoryService.TenantChange(
                            TenantLifecycle.Action.CREATE, "seed-t1-create", DEMO_TENANT, DEMO_TENANT_NAME, null),
                    new DirectoryService.TenantSeed(DEMO_TENANT, DEMO_TENANT_NAME, TenantLifecycle.Quota.defaults(),
                            now.plus(Duration.ofDays(365)), "default/admin"),
                    platform, now, 99);
        }
        DirectoryService.TenantView tenant = directory.getTenant(DEMO_TENANT);
        if (!"ACTIVE".equals(tenant.status())) {
            directory.changeTenant(new DirectoryService.TenantChange(TenantLifecycle.Action.ACTIVATE,
                    "seed-t1-activate", DEMO_TENANT, null, tenant.version()), null, platform, now, 0);
        }
        DirectoryService.Caller admin = DirectoryService.Caller.tenantAdmin("console-seed", DEMO_TENANT,
                "directory:manage");
        if (findOrg("总部") == null) {
            directory.createOrg(DEMO_TENANT, ROOT_ORG, "总部", revision(DEMO_TENANT), admin, now);
        }
        DirectoryService.OrgView hq = findOrg("总部");
        if (findOrg("平台研发部") == null) {
            directory.createOrg(DEMO_TENANT, hq.orgId(), "平台研发部", revision(DEMO_TENANT), admin, now);
        }
        if (findOrg("安全与运维部") == null) {
            directory.createOrg(DEMO_TENANT, hq.orgId(), "安全与运维部", revision(DEMO_TENANT), admin, now);
        }
        if (directory.listMembers(DEMO_TENANT).isEmpty()) {
            DirectoryService.MemberView adminMember = directory.createMember(DEMO_TENANT, null, "default", "admin",
                    "平台管理员", revision(DEMO_TENANT), admin, now);
            DirectoryService.MemberView member = directory.createMember(DEMO_TENANT, null, "default", "zhangsan",
                    "张三", revision(DEMO_TENANT), admin, now);
            directory.assign(DEMO_TENANT, adminMember.memberId(), hq.orgId(),
                    Membership.AssignmentKind.PRIMARY, now, null, revision(DEMO_TENANT), admin, now);
            directory.assign(DEMO_TENANT, member.memberId(), hq.orgId(),
                    Membership.AssignmentKind.PRIMARY, now, null, revision(DEMO_TENANT), admin, now);
        }
        CatalogService.Caller manager = CatalogService.Caller.with("console-seed", DEMO_TENANT, "catalog:manage");
        if (apps().isEmpty()) {
            catalog.importProducts(List.of(
                    new CatalogService.ProductSpec("sandbox-web", "沙箱应用", "admin", DEMO_TENANT, List.of("default")),
                    new CatalogService.ProductSpec("iam-console", "IAM 管理台", "admin", DEMO_TENANT, List.of("default"))
            ), manager, now);
        }
    }

    private DirectoryService.OrgView findOrg(String name) {
        return directory.listOrgs(DEMO_TENANT).stream()
                .filter(o -> name.equals(o.name())).findFirst().orElse(null);
    }

    /** 目录写操作使用 iam_org.directory_revision.version 作为 expectedVersion。 */
    private long revision(String tenantId) {
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT version FROM iam_org.directory_revision WHERE tenant_id = ?")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? rs.getLong(1) : 1L;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("directory revision unavailable", failure);
        }
    }

    // ---------- 管理台写操作（P03 目录 / P04 应用目录，按目录修订号做版本 CAS） ----------

    public DirectoryService.OrgView createOrg(String tenantId, String parentId, String name) {
        return directory.createOrg(tenantId, parentId, name, revision(tenantId), directoryAdmin(tenantId),
                Instant.now());
    }

    public DirectoryService.MemberView createMember(String tenantId, String poolId, String principalId,
                                                    String displayName) {
        return createMember(tenantId, poolId, principalId, displayName, null);
    }

    /** 新增成员；若指定初始主职组织（orgId），同一流程内授予 PRIMARY 任职（成员创建后必须有主职才能调岗）。 */
    public DirectoryService.MemberView createMember(String tenantId, String poolId, String principalId,
                                                    String displayName, String orgId) {
        boolean withOrg = orgId != null && !orgId.isBlank() && !"-".equals(orgId);
        if (withOrg && directory.listOrgs(tenantId).stream().noneMatch(o -> o.orgId().equals(orgId))) {
            throw new DirectoryService.DirectoryException(DirectoryService.ErrorCode.ORG_NOT_FOUND,
                    "org not found in tenant: " + orgId);
        }
        DirectoryService.MemberView member = directory.createMember(tenantId, null, poolId, principalId, displayName,
                revision(tenantId), directoryAdmin(tenantId), Instant.now());
        if (withOrg) {
            assign(tenantId, member.memberId(), orgId, Membership.AssignmentKind.PRIMARY);
        }
        return member;
    }

    /** 分配兼职任职（PART_TIME）。 */
    public DirectoryService.AssignmentView assignPartTime(String tenantId, String memberId, String orgId) {
        return assign(tenantId, memberId, orgId, Membership.AssignmentKind.PART_TIME);
    }

    /** 授予主职任职（PRIMARY）：无在任主职时可用于给新成员设置初始主职；已有主职重叠由领域层拒绝。 */
    public DirectoryService.AssignmentView assignPrimary(String tenantId, String memberId, String orgId) {
        return assign(tenantId, memberId, orgId, Membership.AssignmentKind.PRIMARY);
    }

    private DirectoryService.AssignmentView assign(String tenantId, String memberId, String orgId,
                                                   Membership.AssignmentKind kind) {
        Instant now = Instant.now();
        return directory.assign(tenantId, memberId, orgId, kind, now, null, revision(tenantId),
                directoryAdmin(tenantId), now);
    }

    /** 调整主职：关闭旧主职并开启新主职（同组织或已失效时由领域层拒绝）。 */
    public DirectoryService.MemberView transferPrimary(String tenantId, String memberId, String orgId) {
        Instant now = Instant.now();
        return directory.transferPrimary(tenantId, memberId, orgId, now, revision(tenantId), directoryAdmin(tenantId),
                now);
    }

    /** 停用成员：清理其任职并置为 DISABLED。 */
    public DirectoryService.MemberView dismissMember(String tenantId, String memberId) {
        Instant now = Instant.now();
        return directory.dismissMember(tenantId, memberId, now, revision(tenantId), directoryAdmin(tenantId), now);
    }

    public CatalogService.ImportResult createApp(String appId, String name, String ownerId, String tenantId,
                                                 String poolId) {
        List<String> pools = poolId == null || poolId.isBlank() ? List.of("default") : List.of(poolId.trim());
        return catalog.importProducts(List.of(new CatalogService.ProductSpec(appId, name, ownerId, tenantId, pools)),
                CatalogService.Caller.with("console-admin", tenantId, "catalog:manage"), Instant.now());
    }

    /** 启用/停用应用：按当前版本做乐观锁，停用会提升目录代次。 */
    public CatalogService.AppView toggleApp(String tenantId, String appId, boolean enable) {
        CatalogService.Caller viewer = CatalogService.Caller.with("console-admin", tenantId,
                "catalog:manage", "resource:view");
        CatalogService.AppView app = catalog.getApp(appId, viewer);
        Instant now = Instant.now();
        if (enable) {
            return catalog.enableApp(appId, app.version(), CatalogService.Caller.with("console-admin", tenantId,
                    "catalog:manage"), now);
        }
        catalog.disableApp(appId, app.version(), CatalogService.Caller.with("console-admin", tenantId,
                "catalog:manage"), now);
        return catalog.getApp(appId, viewer);
    }

    private static DirectoryService.Caller directoryAdmin(String tenantId) {
        return DirectoryService.Caller.tenantAdmin("console-admin", tenantId, "directory:manage");
    }
}
