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
            directory.createOrg(DEMO_TENANT, ROOT_ORG, "总部", revision(), admin, now);
        }
        DirectoryService.OrgView hq = findOrg("总部");
        if (findOrg("平台研发部") == null) {
            directory.createOrg(DEMO_TENANT, hq.orgId(), "平台研发部", revision(), admin, now);
        }
        if (findOrg("安全与运维部") == null) {
            directory.createOrg(DEMO_TENANT, hq.orgId(), "安全与运维部", revision(), admin, now);
        }
        if (directory.listMembers(DEMO_TENANT).isEmpty()) {
            DirectoryService.MemberView adminMember = directory.createMember(DEMO_TENANT, null, "default", "admin",
                    "平台管理员", revision(), admin, now);
            DirectoryService.MemberView member = directory.createMember(DEMO_TENANT, null, "default", "zhangsan",
                    "张三", revision(), admin, now);
            directory.assign(DEMO_TENANT, adminMember.memberId(), hq.orgId(),
                    Membership.AssignmentKind.PRIMARY, now, null, revision(), admin, now);
            directory.assign(DEMO_TENANT, member.memberId(), hq.orgId(),
                    Membership.AssignmentKind.PRIMARY, now, null, revision(), admin, now);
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
    private long revision() {
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT version FROM iam_org.directory_revision WHERE tenant_id = ?")) {
            query.setString(1, DEMO_TENANT);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? rs.getLong(1) : 1L;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("directory revision unavailable", failure);
        }
    }
}
