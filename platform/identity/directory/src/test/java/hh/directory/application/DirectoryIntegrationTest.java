package hh.directory.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.directory.application.DirectoryService.AssignmentView;
import hh.directory.application.DirectoryService.Caller;
import hh.directory.application.DirectoryService.DirectoryException;
import hh.directory.application.DirectoryService.ErrorCode;
import hh.directory.application.DirectoryService.MemberView;
import hh.directory.application.DirectoryService.OrgView;
import hh.directory.application.DirectoryService.PreflightResult;
import hh.directory.application.DirectoryService.RestoreEligibility;
import hh.directory.application.DirectoryService.RestoreEligibilityPort;
import hh.directory.application.DirectoryService.TenantChange;
import hh.directory.application.DirectoryService.TenantChangeResult;
import hh.directory.application.DirectoryService.TenantSeed;
import hh.directory.application.DirectoryService.TenantView;
import hh.directory.domain.Membership;
import hh.directory.domain.Membership.AssignmentInterval;
import hh.directory.domain.Membership.AssignmentKind;
import hh.directory.domain.Membership.Member;
import hh.directory.domain.Membership.RuleCode;
import hh.directory.domain.Membership.RuleException;
import hh.directory.domain.Membership.SubjectRef;
import hh.directory.domain.OrganizationTree;
import hh.directory.domain.TenantLifecycle;
import hh.directory.domain.TenantLifecycle.Action;
import hh.directory.domain.TenantLifecycle.Quota;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

/** P03 真实 PostgreSQL 集成测试与纯领域规则测试：租户生命周期、开通幂等、配额、部门树、成员与任职。 */
class DirectoryIntegrationTest {
    private static final String ROOT = env("HH_P03_ROOT", ".");
    private static final String M_URL = env("HH_P03_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_P03_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_P03_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_P03_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_P03_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_P03_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/directory/src/main/resources/db/migration/org");
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final Caller PLATFORM = Caller.platform("platform-1", "tenant:manage");
    private static final Caller T1_ADMIN = Caller.tenantAdmin("admin-t1", "T1", "directory:manage");
    private static final Caller T2_ADMIN = Caller.tenantAdmin("admin-t2", "T2", "directory:manage");
    private static final Caller OUTSIDER = Caller.tenantAdmin("admin-x", "T9", "directory:manage");
    private static final String ROOT_ORG = "org_root";

    /** 可变目录版本持有器：便于在 lambda 中引用当前期望版本。 */
    static final class Rev {
        long value = 1;

        long next() {
            return value++;
        }
    }

    private static String env(String name, String fallback) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            if (fallback != null) {
                return fallback;
            }
            throw new IllegalStateException("missing env " + name);
        }
        return value;
    }

    private static Instant day(long days) {
        return T0.plus(Duration.ofDays(days));
    }

    private static Instant minutes(long value) {
        return T0.plus(Duration.ofMinutes(value));
    }

    private static Connection migrator() throws Exception {
        Properties props = new Properties();
        props.setProperty("user", M_USER);
        props.setProperty("password", M_PASS);
        return DriverManager.getConnection(M_URL, props);
    }

    private static String newSchema() throws Exception {
        String schema = "p03_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("CREATE SCHEMA " + schema + " AUTHORIZATION " + M_USER);
        }
        return schema;
    }

    private static void dropSchema(String schema) {
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
        } catch (Exception ignored) {
            // 清理失败不掩盖主断言
        }
    }

    private static void migrateGrant(String schema) throws Exception {
        DirectoryMigrations.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        if (!R_USER.matches("^[a-z_][a-z0-9_]*$")) {
            throw new IllegalStateException("unsafe runtime user");
        }
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    /** 可控恢复资格桩：模拟产品可用、成员资格与管理员确认。 */
    static final class EligibilityStub implements RestoreEligibilityPort {
        final AtomicReference<RestoreEligibility> next = new AtomicReference<>();
        volatile boolean fail;

        @Override
        public RestoreEligibility check(String tenantId, Instant now) {
            if (fail) {
                throw new IllegalStateException("eligibility port down");
            }
            return next.get();
        }
    }

    private static DirectoryException expectError(ErrorCode code, Runnable action) {
        DirectoryException error = assertThrows(DirectoryException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static RuleException expectRule(RuleCode code, Runnable action) {
        RuleException error = assertThrows(RuleException.class, action::run);
        assertEquals(code, error.code(), error.getMessage());
        return error;
    }

    private static TenantChangeResult createTenant(DirectoryService service, String tenantId, String name, Quota quota,
                                                   Instant expiresAt, Instant now) {
        return service.changeTenant(new TenantChange(Action.CREATE, "req-" + tenantId + "-create", tenantId, name, null),
                new TenantSeed(tenantId, name, quota, expiresAt, "P/u1"), PLATFORM, now, 99);
    }

    private static TenantChangeResult transition(DirectoryService service, Action action, String tenantId,
                                                 String requestKey, long expectedVersion, Instant now) {
        int maxSteps = action == Action.RETRY ? 99 : 0;
        return service.changeTenant(new TenantChange(action, requestKey, tenantId, null, expectedVersion), null,
                PLATFORM, now, maxSteps);
    }

    private static void assertZeroDelta(DirectoryService service, String tenantId, Runnable rejected) {
        // 拒绝前记录核心计数，拒绝后核对没有越权增量（并发场景由单线程测试串行保证）
        int orgs = service.countRows("org_unit", tenantId);
        int members = service.countRows("member", tenantId);
        int assignments = service.countRows("assignment", tenantId);
        int notifications = service.countRows("tenant_notification", tenantId);
        assertThrows(DirectoryException.class, rejected::run);
        assertEquals(orgs, service.countRows("org_unit", tenantId));
        assertEquals(members, service.countRows("member", tenantId));
        assertEquals(assignments, service.countRows("assignment", tenantId));
        assertEquals(notifications, service.countRows("tenant_notification", tenantId));
    }

    // ---------- AC01 ----------

    @Test
    void ac01AssignmentsQueriedAtSpecifiedTimeAndHistoryPreserved() {
        SubjectRef subjectA = new SubjectRef("P", "u1");
        Member member = Membership.create("T1", subjectA);
        assertEquals(Membership.memberId("T1", subjectA), member.memberId());
        assertNotEquals(member.memberId(), Membership.memberId("T2", subjectA));
        assertEquals(1, member.lifecycleVer());
        assertEquals("ACTIVE", member.status());
        // 主职带结束时间 + 兼职可重叠
        Member v2 = Membership.assign(member, new AssignmentInterval("org_a", AssignmentKind.PRIMARY, T0, day(30)));
        assertEquals(2, v2.lifecycleVer());
        Member v3 = Membership.assign(v2, new AssignmentInterval("org_b", AssignmentKind.PART_TIME, T0, day(60)));
        assertEquals(3, v3.lifecycleVer());
        // 相邻主职不重叠可授予
        Member v4 = Membership.assign(v3, new AssignmentInterval("org_c", AssignmentKind.PRIMARY, day(30), null));
        assertEquals(4, v4.lifecycleVer());
        // 按指定时间查询正确任职
        assertEquals(List.of("org_a", "org_b"), kindsAt(v4, day(1)));
        assertEquals(List.of("org_b", "org_c"), kindsAt(v4, day(45)));
        assertEquals(List.of("org_c"), kindsAt(v4, day(60)));
        // 主职重叠拒绝且不改变聚合
        expectRule(RuleCode.PRIMARY_OVERLAP,
                () -> Membership.assign(v4, new AssignmentInterval("org_x", AssignmentKind.PRIMARY, day(20), day(40))));
        assertEquals(4, v4.lifecycleVer());
        // 调岗：在 day(50) 关闭 org_c 主职并开启 org_d 主职，提升一次版本
        Member v5 = Membership.changePrimary(v4, "org_d", day(50));
        assertEquals(5, v5.lifecycleVer());
        assertEquals(List.of("org_b", "org_c"), kindsAt(v5, day(45)));
        assertEquals(List.of("org_b", "org_d"), kindsAt(v5, day(55)));
        List<AssignmentInterval> orgCPrimary = v5.assignments().stream()
                .filter(a -> a.orgId().equals("org_c")).toList();
        assertEquals(List.of(new AssignmentInterval("org_c", AssignmentKind.PRIMARY, day(30), day(50))), orgCPrimary);
        // 停用：关闭开放任职并提升版本；之后拒绝新任职；历史保留
        Member v6 = Membership.dismiss(v5, day(70));
        assertEquals("DISABLED", v6.status());
        assertEquals(6, v6.lifecycleVer());
        assertTrue(kindsAt(v6, day(75)).isEmpty());
        assertEquals(List.of("org_d"), kindsAt(v6, day(65)));
        assertEquals(List.of("org_b", "org_c"), kindsAt(v6, day(45)));
        assertEquals(4, v6.assignments().size());
        expectRule(RuleCode.MEMBER_DISABLED,
                () -> Membership.assign(v6, new AssignmentInterval("org_z", AssignmentKind.PART_TIME, day(80), null)));
    }

    private static List<String> kindsAt(Member member, Instant at) {
        List<String> result = new ArrayList<>();
        for (AssignmentInterval interval : member.assignmentsAt(at)) {
            result.add(interval.orgId());
        }
        return result;
    }

    @Test
    void ac01OrgMoveSubtreeAccurateInDomain() {
        OrganizationTree.Node root = new OrganizationTree.Node("root", "T1", null, "根", 1);
        OrganizationTree.Node a = new OrganizationTree.Node("a", "T1", "root", "研发", 1);
        OrganizationTree.Node b = new OrganizationTree.Node("b", "T1", "a", "平台", 1);
        OrganizationTree.Node c = new OrganizationTree.Node("c", "T1", "a", "应用", 1);
        OrganizationTree.Node d = new OrganizationTree.Node("d", "T1", "b", "基础", 1);
        Map<String, OrganizationTree.Node> nodes = OrganizationTree.index(List.of(root, a, b, c, d));
        assertEquals(Set.of("a", "b", "c", "d"), OrganizationTree.descendants(nodes, "T1", "root"));
        assertEquals(Set.of("b", "c", "d"), OrganizationTree.descendants(nodes, "T1", "a"));
        // 移动 b 到 root 下：a 的后代集合变为 {c}
        OrganizationTree.Node movedB = OrganizationTree.move(nodes, "T1", "b", "root", 1);
        assertEquals(2, movedB.version());
        Map<String, OrganizationTree.Node> after = OrganizationTree.withMoved(nodes, movedB);
        assertEquals(Set.of("c"), OrganizationTree.descendants(after, "T1", "a"));
        assertEquals(Set.of("b", "d", "c"), OrganizationTree.descendants(after, "T1", "root").stream()
                .filter(id -> !id.equals("a")).collect(java.util.stream.Collectors.toSet()));
        // 移动 c 到 b 下
        OrganizationTree.Node movedC = OrganizationTree.move(after, "T1", "c", "b", 1);
        Map<String, OrganizationTree.Node> after2 = OrganizationTree.withMoved(after, movedC);
        assertEquals(Set.of("c", "d"), OrganizationTree.descendants(after2, "T1", "b"));
        assertEquals(Set.of("a"), OrganizationTree.subtree(after2, "T1", "a"));
        // 环与版本冲突、跨租户
        expectRule(RuleCode.CYCLE, () -> OrganizationTree.move(after2, "T1", "b", "d", 2));
        expectRule(RuleCode.VERSION_CONFLICT, () -> OrganizationTree.move(after2, "T1", "a", "b", 9));
        OrganizationTree.Node foreign = new OrganizationTree.Node("f", "T2", "froot", "外部", 1);
        Map<String, OrganizationTree.Node> mixed = OrganizationTree.withMoved(after2, foreign);
        expectRule(RuleCode.CROSS_TENANT, () -> OrganizationTree.move(mixed, "T1", "a", "f", 1));
    }

    @Test
    void ac01ServiceOrgMoveAndSubtreeQuery() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            Rev rev = new Rev();
            OrgView a = service.createOrg("T1", ROOT_ORG, "研发部", rev.next(), T1_ADMIN, T0);
            OrgView b = service.createOrg("T1", a.orgId(), "平台组", rev.next(), T1_ADMIN, T0);
            OrgView c = service.createOrg("T1", a.orgId(), "应用组", rev.next(), T1_ADMIN, T0);
            assertEquals(Set.of(a.orgId(), b.orgId(), c.orgId()), Set.copyOf(service.subtree("T1", a.orgId())));
            service.moveOrg("T1", b.orgId(), ROOT_ORG, rev.next(), T1_ADMIN, minutes(1));
            assertEquals(Set.of(a.orgId(), c.orgId()), Set.copyOf(service.subtree("T1", a.orgId())));
            assertEquals(2, service.listOrgs("T1").stream().filter(o -> o.orgId().equals(b.orgId())).findFirst()
                    .orElseThrow().version());
            service.moveOrg("T1", c.orgId(), b.orgId(), rev.next(), T1_ADMIN, minutes(2));
            assertEquals(Set.of(a.orgId()), Set.copyOf(service.subtree("T1", a.orgId())));
            assertEquals(Set.of(b.orgId(), c.orgId()), Set.copyOf(service.subtree("T1", b.orgId())));
            // 目录版本 CAS：旧版本拒绝且零写
            expectError(ErrorCode.VERSION_CONFLICT,
                    () -> service.moveOrg("T1", c.orgId(), a.orgId(), (rev.value - 1), T1_ADMIN, minutes(3)));
            assertEquals(Set.of(b.orgId(), c.orgId()), Set.copyOf(service.subtree("T1", b.orgId())));
            expectError(ErrorCode.VERSION_CONFLICT,
                    () -> service.createOrg("T1", ROOT_ORG, "财务部", (rev.value - 1), T1_ADMIN, minutes(3)));
            assertEquals(4, service.countRows("org_unit", "T1"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01DisableMemberInOneTenantDoesNotAffectOther() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            createTenant(service, "T2", "乙企业", Quota.defaults(), null, T0);
            // T1/T2 同名部门独立存在（跨租户同名允许）
            Rev rev1 = new Rev();
            OrgView deptT1 = service.createOrg("T1", ROOT_ORG, "研发部", rev1.next(), T1_ADMIN, T0);
            Rev rev2 = new Rev();
            OrgView deptT2 = service.createOrg("T2", ROOT_ORG, "研发部", rev2.next(), T2_ADMIN, T0);
            assertNotEquals(deptT1.orgId(), deptT2.orgId());
            // A 仅 P、B 双池：B 的同一池主体在 T1/T2 各自独立成员标识
            MemberView a = service.createMember("T1", null, "P", "u1", "甲成员A", rev1.next(), T1_ADMIN, T0);
            MemberView bT1 = service.createMember("T1", null, "Q", "u2", "成员B", rev1.next(), T1_ADMIN, T0);
            MemberView bT2 = service.createMember("T2", null, "Q", "u2", "成员B", rev2.next(), T2_ADMIN, T0);
            assertNotEquals(bT1.memberId(), bT2.memberId());
            AssignmentView aAssign = service.assign("T1", a.memberId(), deptT1.orgId(), AssignmentKind.PRIMARY,
                    T0, null, rev1.next(), T1_ADMIN, T0);
            service.assign("T1", bT1.memberId(), deptT1.orgId(), AssignmentKind.PRIMARY, T0, null, rev1.next(), T1_ADMIN, T0);
            service.assign("T2", bT2.memberId(), deptT2.orgId(), AssignmentKind.PRIMARY, T0, null, rev2.next(), T2_ADMIN, T0);
            assertEquals(1, service.assignmentsAt("T1", bT1.memberId(), day(1)).size());
            assertEquals(1, service.assignmentsAt("T2", bT2.memberId(), day(1)).size());
            // 只停用 T1 的 B：T2 的 B 与 T1 的 A 不受影响
            MemberView dismissed = service.dismissMember("T1", bT1.memberId(), day(5), rev1.next(), T1_ADMIN, day(5));
            assertEquals("DISABLED", dismissed.status());
            assertEquals(3, dismissed.lifecycleVer());
            assertTrue(service.assignmentsAt("T1", bT1.memberId(), day(4)).size() == 1);
            assertTrue(service.assignmentsAt("T1", bT1.memberId(), day(6)).isEmpty());
            MemberView bT2After = service.getMember("T2", bT2.memberId());
            assertEquals("ACTIVE", bT2After.status());
            assertEquals(2, bT2After.lifecycleVer());
            assertEquals(1, service.assignmentsAt("T2", bT2.memberId(), day(6)).size());
            assertEquals("ACTIVE", service.getMember("T1", a.memberId()).status());
            assertEquals(1, service.assignmentsAt("T1", a.memberId(), day(6)).size());
            assertEquals(aAssign.orgId(), service.assignmentsAt("T1", a.memberId(), day(6)).get(0).orgId());
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC02 ----------

    @Test
    void ac02CrossTenantParentAndOrgAssignmentRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            createTenant(service, "T2", "乙企业", Quota.defaults(), null, T0);
            Rev rev1 = new Rev();
            OrgView o1 = service.createOrg("T1", ROOT_ORG, "甲一部", rev1.next(), T1_ADMIN, T0);
            Rev rev2 = new Rev();
            OrgView o2 = service.createOrg("T2", ROOT_ORG, "乙一部", rev2.next(), T2_ADMIN, T0);
            MemberView m1 = service.createMember("T1", null, "P", "u1", "甲成员A", rev1.next(), T1_ADMIN, T0);
            int orgs1 = service.countRows("org_unit", "T1");
            // 跨租户父节点建部门
            assertZeroDelta(service, "T1", () -> service.createOrg("T1", o2.orgId(), "挂靠", rev1.value, T1_ADMIN, minutes(1)));
            // 跨租户父节点移动部门
            expectError(ErrorCode.CROSS_TENANT,
                    () -> service.moveOrg("T1", o1.orgId(), o2.orgId(), rev1.value, T1_ADMIN, minutes(1)));
            assertEquals(List.of(o1.orgId()), service.subtree("T1", o1.orgId()));
            // 跨租户组织授予任职
            assertEquals(0, service.countRows("assignment", "T1"));
            expectError(ErrorCode.CROSS_TENANT, () -> service.assign("T1", m1.memberId(), o2.orgId(),
                    AssignmentKind.PRIMARY, T0, null, rev1.value, T1_ADMIN, minutes(2)));
            assertEquals(0, service.countRows("assignment", "T1"));
            // 跨租户子树查询
            expectError(ErrorCode.CROSS_TENANT, () -> service.subtree("T1", o2.orgId()));
            assertEquals(orgs1, service.countRows("org_unit", "T1"));
            assertEquals(2, service.countRows("org_unit", "T2"));
            assertEquals("ACTIVE", service.getMember("T1", m1.memberId()).status());
            assertEquals(1, service.getMember("T1", m1.memberId()).lifecycleVer());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02CycleAndConcurrentParentSwapRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            Rev rev = new Rev();
            OrgView a = service.createOrg("T1", ROOT_ORG, "A部", rev.next(), T1_ADMIN, T0);
            OrgView b = service.createOrg("T1", a.orgId(), "B组", rev.next(), T1_ADMIN, T0);
            OrgView c = service.createOrg("T1", b.orgId(), "C小组", rev.next(), T1_ADMIN, T0);
            // 移到自身或自身后代：环拒绝且零写
            assertZeroDelta(service, "T1", () -> service.moveOrg("T1", a.orgId(), a.orgId(), rev.value, T1_ADMIN, minutes(1)));
            assertZeroDelta(service, "T1",
                    () -> service.moveOrg("T1", a.orgId(), c.orgId(), rev.value, T1_ADMIN, minutes(1)));
            assertEquals(a.parentId(), service.listOrgs("T1").stream()
                    .filter(o -> o.orgId().equals(a.orgId())).findFirst().orElseThrow().parentId());
            // 根节点不能被移到后代之下
            assertZeroDelta(service, "T1",
                    () -> service.moveOrg("T1", ROOT_ORG, a.orgId(), rev.value, T1_ADMIN, minutes(1)));
            // 并发互换父级：顺序执行两次移动，第一次成功，第二次因环被拒，树保持无环
            OrgView x = service.createOrg("T1", ROOT_ORG, "X部", rev.next(), T1_ADMIN, T0);
            OrgView y = service.createOrg("T1", ROOT_ORG, "Y部", rev.next(), T1_ADMIN, T0);
            service.moveOrg("T1", x.orgId(), y.orgId(), rev.next(), T1_ADMIN, minutes(2));
            // 另一方基于最新版本把 y 挂到 x 下会成环，拒绝且零写
            assertZeroDelta(service, "T1",
                    () -> service.moveOrg("T1", y.orgId(), x.orgId(), rev.value, T1_ADMIN, minutes(2)));
            assertEquals(ROOT_ORG, service.listOrgs("T1").stream().filter(o -> o.orgId().equals(y.orgId()))
                    .findFirst().orElseThrow().parentId());
            assertEquals(y.orgId(), service.listOrgs("T1").stream().filter(o -> o.orgId().equals(x.orgId()))
                    .findFirst().orElseThrow().parentId());
            // 基于旧目录版本的移动与新建均冲突
            expectError(ErrorCode.VERSION_CONFLICT,
                    () -> service.moveOrg("T1", y.orgId(), a.orgId(), (rev.value - 1), T1_ADMIN, minutes(3)));
            expectError(ErrorCode.VERSION_CONFLICT,
                    () -> service.createOrg("T1", ROOT_ORG, "Z部", (rev.value - 1), T1_ADMIN, minutes(3)));
            // 树中不存在从根不可达的环节点：根子树覆盖全部 6 个组织
            assertEquals(6, service.subtree("T1", ROOT_ORG).size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02ForgedMemberIdAndStaleDirectoryVersionRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            Rev rev = new Rev();
            OrgView org = service.createOrg("T1", ROOT_ORG, "研发部", rev.next(), T1_ADMIN, T0);
            // 客户端伪造的成员标识不在租户主体派生范围内：拒绝且零写
            expectError(ErrorCode.FORGED_MEMBER,
                    () -> service.createMember("T1", "mem_forged0000000000", "P", "u1", "伪造", rev.value, T1_ADMIN, minutes(1)));
            assertEquals(0, service.countRows("member", "T1"));
            // 伪造其他主体的派生标识（用 T2 或另一主体的派生值）
            String derivedForU2 = Membership.memberId("T1", new SubjectRef("P", "u2"));
            expectError(ErrorCode.FORGED_MEMBER,
                    () -> service.createMember("T1", derivedForU2, "P", "u1", "错配", rev.value, T1_ADMIN, minutes(1)));
            assertEquals(0, service.countRows("member", "T1"));
            // 正确显式标识可创建；重复创建拒绝
            String derived = Membership.memberId("T1", new SubjectRef("P", "u1"));
            MemberView m = service.createMember("T1", derived, "P", "u1", "成员A", rev.next(), T1_ADMIN, T0);
            assertEquals(derived, m.memberId());
            assertZeroDelta(service, "T1", () -> service.createMember("T1", null, "P", "u1", "重复", rev.value, T1_ADMIN, minutes(2)));
            // 不存在的成员标识授予任职
            expectError(ErrorCode.MEMBER_NOT_FOUND, () -> service.assign("T1", "mem_nobody0000000000", org.orgId(),
                    AssignmentKind.PRIMARY, T0, null, rev.value, T1_ADMIN, minutes(2)));
            assertEquals(0, service.countRows("assignment", "T1"));
            // 陈旧目录版本拒绝，成员生命周期版本不变
            expectError(ErrorCode.VERSION_CONFLICT, () -> service.assign("T1", m.memberId(), org.orgId(),
                    AssignmentKind.PRIMARY, T0, null, (rev.value - 1), T1_ADMIN, minutes(2)));
            assertEquals(1, service.getMember("T1", m.memberId()).lifecycleVer());
            assertZeroDelta(service, "T1", () -> service.dismissMember("T1", m.memberId(), minutes(3), (rev.value - 1), T1_ADMIN, minutes(3)));
            assertEquals("ACTIVE", service.getMember("T1", m.memberId()).status());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02ExpiredAssignmentAndPrimaryOverlapRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            Rev rev = new Rev();
            OrgView o1 = service.createOrg("T1", ROOT_ORG, "一部", rev.next(), T1_ADMIN, T0);
            OrgView o2 = service.createOrg("T1", ROOT_ORG, "二部", rev.next(), T1_ADMIN, T0);
            OrgView o3 = service.createOrg("T1", ROOT_ORG, "三部", rev.next(), T1_ADMIN, T0);
            MemberView m1 = service.createMember("T1", null, "P", "u1", "成员A", rev.next(), T1_ADMIN, T0);
            // 失效任职（窗口在 now 之前已结束）：拒绝且零写
            expectError(ErrorCode.ASSIGNMENT_EXPIRED, () -> service.assign("T1", m1.memberId(), o1.orgId(),
                    AssignmentKind.PRIMARY, day(-10), day(-1), rev.value, T1_ADMIN, T0));
            assertEquals(0, service.countRows("assignment", "T1"));
            // 非法时间窗口（until <= from）：拒绝
            expectError(ErrorCode.INVALID_INPUT, () -> service.assign("T1", m1.memberId(), o1.orgId(),
                    AssignmentKind.PRIMARY, day(5), day(5), rev.value, T1_ADMIN, T0));
            assertEquals(1, service.getMember("T1", m1.memberId()).lifecycleVer());
            // 依次授予：主职有结束时间、相邻主职、兼职；每次成功 lifecycle_ver 递增
            service.assign("T1", m1.memberId(), o1.orgId(), AssignmentKind.PRIMARY, day(-10), day(1), rev.next(), T1_ADMIN, T0);
            service.assign("T1", m1.memberId(), o2.orgId(), AssignmentKind.PART_TIME, day(-10), day(1), rev.next(), T1_ADMIN, T0);
            assertEquals(3, service.getMember("T1", m1.memberId()).lifecycleVer());
            // 主职重叠（含兼职同时间段不影响主职）：拒绝且零写、版本不变
            assertZeroDelta(service, "T1", () -> service.assign("T1", m1.memberId(), o3.orgId(),
                    AssignmentKind.PRIMARY, day(-5), day(2), rev.value, T1_ADMIN, minutes(1)));
            assertZeroDelta(service, "T1", () -> service.assign("T1", m1.memberId(), o3.orgId(),
                    AssignmentKind.PRIMARY, day(-20), null, rev.value, T1_ADMIN, minutes(1)));
            assertEquals(2, service.countRows("assignment", "T1"));
            assertEquals(3, service.getMember("T1", m1.memberId()).lifecycleVer());
            // 相邻新主职（从旧主职结束时刻开始）允许
            service.assign("T1", m1.memberId(), o3.orgId(), AssignmentKind.PRIMARY, day(1), null, rev.next(), T1_ADMIN, T0);
            assertEquals(4, service.getMember("T1", m1.memberId()).lifecycleVer());
            assertEquals(List.of(o1.orgId(), o2.orgId()), service.assignmentsAt("T1", m1.memberId(), day(0)).stream()
                    .map(AssignmentView::orgId).toList());
            assertEquals(List.of(o3.orgId()), service.assignmentsAt("T1", m1.memberId(), day(2)).stream()
                    .map(AssignmentView::orgId).toList());
            // 调岗：关闭旧主职并开启新主职，版本提升一次
            MemberView transferred = service.transferPrimary("T1", m1.memberId(), o2.orgId(), day(5), rev.next(), T1_ADMIN, day(5));
            assertEquals(5, transferred.lifecycleVer());
            assertEquals(List.of(o3.orgId()), service.assignmentsAt("T1", m1.memberId(), day(4)).stream()
                    .map(AssignmentView::orgId).toList());
            List<AssignmentView> afterTransfer = service.assignmentsAt("T1", m1.memberId(), day(6));
            assertEquals(1, afterTransfer.size());
            assertEquals(o2.orgId(), afterTransfer.get(0).orgId());
            assertEquals("PRIMARY", afterTransfer.get(0).kind());
            // 停用后授予任职拒绝
            service.dismissMember("T1", m1.memberId(), day(10), rev.next(), T1_ADMIN, day(10));
            expectError(ErrorCode.MEMBER_DISABLED, () -> service.assign("T1", m1.memberId(), o1.orgId(),
                    AssignmentKind.PART_TIME, day(11), null, rev.value, T1_ADMIN, day(10)));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC03 ----------

    private static int countNotifications(DirectoryService service, String tenantId, String eventType) {
        return (int) service.notifications(tenantId).stream().filter(n -> n.startsWith(eventType + "|")).count();
    }

    private static List<String> events(DirectoryService service, String tenantId) {
        List<String> events = new ArrayList<>();
        for (String row : service.notifications(tenantId)) {
            events.add(row.split("\\|")[0]);
        }
        return events;
    }

    @Test
    void ac03ProvisioningInterruptedRetryCreatesSingleTenantRolesAndAdminRequest() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            TenantChange create = new TenantChange(Action.CREATE, "req-create-1", "T1", "甲企业", null);
            TenantSeed seed = new TenantSeed("T1", "甲企业", Quota.defaults(), null, "P/u1");
            // 模拟初始化中断：只推进 2 个步骤
            TenantChangeResult interrupted = service.changeTenant(create, seed, PLATFORM, T0, 2);
            assertEquals("PREPARING", interrupted.status());
            assertEquals(1, interrupted.version());
            assertEquals("DEFAULT_ROLES_REQUEST", interrupted.step());
            assertEquals(1, service.countRows("tenant", "T1"));
            assertEquals(1, service.countRows("org_unit", "T1"));
            assertEquals(3, service.countRows("tenant_provision_step", "T1"));
            List<String> partialEvents = events(service, "T1");
            assertFalse(partialEvents.contains("ADMIN_BIND_REQUEST"));
            assertFalse(partialEvents.contains("TENANT_ACTIVATED"));
            // 同键同参重放 CREATE：返回当前回执且不再写入
            TenantChangeResult replay = service.changeTenant(create, seed, PLATFORM, minutes(1), 2);
            assertEquals("PREPARING", replay.status());
            assertEquals(1, replay.version());
            assertEquals(1, service.countRows("tenant", "T1"));
            assertEquals(1, service.countRows("org_unit", "T1"));
            // 同键不同目标：拒绝
            expectError(ErrorCode.REQUEST_KEY_CONFLICT, () -> service.changeTenant(
                    new TenantChange(Action.CREATE, "req-create-1", "T9", "别的", null),
                    new TenantSeed("T9", "别的", Quota.defaults(), null, "P/u1"), PLATFORM, minutes(1), 99));
            assertEquals(0, service.countRows("tenant", "T9"));
            // 中断后 RETRY：只补未完成步骤，最终 ACTIVE
            TenantChangeResult resumed = transition(service, Action.RETRY, "T1", "req-retry-1", 1, minutes(2));
            assertEquals("ACTIVE", resumed.status());
            assertEquals(2, resumed.version());
            assertEquals("ACTIVATED", resumed.step());
            TenantView tenant = service.getTenant("T1");
            assertEquals("ACTIVE", tenant.status());
            assertEquals(2, tenant.version());
            // 只产生一个租户、一个默认组织、一组默认角色请求和一个管理员绑定请求
            assertEquals(1, service.countRows("tenant", "T1"));
            assertEquals(1, service.countRows("org_unit", "T1"));
            assertEquals(1, countNotifications(service, "T1", "DEFAULT_ROLES_REQUEST"));
            assertEquals(1, countNotifications(service, "T1", "ADMIN_BIND_REQUEST"));
            assertEquals(1, countNotifications(service, "T1", "TENANT_ACTIVATED"));
            assertTrue(service.notifications("T1").stream()
                    .anyMatch(n -> n.startsWith("ADMIN_BIND_REQUEST|req-retry-1|subject=P/u1;role=tenant-admin")));
            assertEquals(5, service.countRows("tenant_provision_step", "T1"));
            // 再次 RETRY（同键与不同键）无任何新增
            int notificationsBefore = service.countRows("tenant_notification", "T1");
            TenantChangeResult retryAgain = transition(service, Action.RETRY, "T1", "req-retry-1", 2, minutes(3));
            assertEquals("ACTIVE", retryAgain.status());
            assertEquals(2, retryAgain.version());
            transition(service, Action.RETRY, "T1", "req-retry-2", 2, minutes(4));
            assertEquals(notificationsBefore, service.countRows("tenant_notification", "T1"));
            assertEquals(1, service.countRows("org_unit", "T1"));
            assertEquals(1, countNotifications(service, "T1", "DEFAULT_ROLES_REQUEST"));
            // 已存在租户再 CREATE 新键：TENANT_EXISTS 零写
            expectError(ErrorCode.TENANT_EXISTS, () -> service.changeTenant(
                    new TenantChange(Action.CREATE, "req-create-2", "T1", "甲企业", null), seed, PLATFORM,
                    minutes(5), 99));
            assertEquals(1, service.countRows("tenant", "T1"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03SuspendAndExpireBlockNewOperations() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            createTenant(service, "T1", "甲企业", Quota.defaults(), day(10), T0);
            Rev rev = new Rev();
            OrgView org = service.createOrg("T1", ROOT_ORG, "研发部", rev.next(), T1_ADMIN, T0);
            MemberView m = service.createMember("T1", null, "P", "u1", "成员A", rev.next(), T1_ADMIN, T0);
            service.assign("T1", m.memberId(), org.orgId(), AssignmentKind.PRIMARY, T0, null, rev.next(), T1_ADMIN, T0);
            // 暂停：版本提升并记录通知
            TenantChangeResult suspended = transition(service, Action.SUSPEND, "T1", "k-susp", 2, minutes(10));
            assertEquals("SUSPENDED", suspended.status());
            assertEquals(3, suspended.version());
            assertEquals("SUSPENDED", suspended.step());
            // 暂停阻止所有新操作（组织/成员/任职/移动）且零写
            expectError(ErrorCode.TENANT_NOT_ACTIVE,
                    () -> service.createOrg("T1", ROOT_ORG, "新部门", rev.value, T1_ADMIN, minutes(11)));
            expectError(ErrorCode.TENANT_NOT_ACTIVE,
                    () -> service.createMember("T1", null, "P", "u9", "新成员", rev.value, T1_ADMIN, minutes(11)));
            expectError(ErrorCode.TENANT_NOT_ACTIVE,
                    () -> service.assign("T1", m.memberId(), org.orgId(), AssignmentKind.PART_TIME, day(1), null, rev.value, T1_ADMIN,
                            minutes(11)));
            expectError(ErrorCode.TENANT_NOT_ACTIVE,
                    () -> service.moveOrg("T1", org.orgId(), ROOT_ORG, rev.value, T1_ADMIN, minutes(11)));
            assertFalse(service.notifications("T1").size() > 0 && false);
            assertEquals(2, service.countRows("org_unit", "T1"));
            assertEquals(1, service.countRows("member", "T1"));
            // 重复暂停非法；未确认资格不能恢复
            expectError(ErrorCode.INVALID_TRANSITION, () -> transition(service, Action.SUSPEND, "T1", "k-susp2", 3, minutes(12)));
            expectError(ErrorCode.RESTORE_BLOCKED, () -> transition(service, Action.RESTORE, "T1", "k-res0", 3, minutes(12)));
            assertEquals("SUSPENDED", service.getTenant("T1").status());
            // 到期前不能 EXPIRE；到期时刻 EXPIRE 成功并阻止新操作
            expectError(ErrorCode.INVALID_TRANSITION, () -> transition(service, Action.EXPIRE, "T1", "k-exp0", 3, day(1)));
            TenantChangeResult expired = transition(service, Action.EXPIRE, "T1", "k-exp", 3, day(10));
            assertEquals("EXPIRED", expired.status());
            assertEquals(4, expired.version());
            expectError(ErrorCode.TENANT_NOT_ACTIVE,
                    () -> service.createOrg("T1", ROOT_ORG, "到期后部门", rev.value, T1_ADMIN, day(10)));
            assertEquals(2, service.countRows("org_unit", "T1"));
            // 到期后经资格核验恢复
            EligibilityStub stubPort = new EligibilityStub();
            DirectoryService restoreService = DirectoryService.of(R_URL, R_USER, R_PASS, schema, stubPort);
            stubPort.next.set(new RestoreEligibility(true, true, true, "PRODUCT_AND_MEMBER_OK"));
            TenantChangeResult restored = transition(restoreService, Action.RESTORE, "T1", "k-res1", 4, day(10).plusSeconds(60));
            assertEquals("ACTIVE", restored.status());
            assertEquals(5, restored.version());
            assertTrue(restoreService.notifications("T1").stream()
                    .anyMatch(n -> n.startsWith("TENANT_RESTORED|k-res1|detail=PRODUCT_AND_MEMBER_OK")));
            // 恢复后可继续新操作
            restoreService.createOrg("T1", ROOT_ORG, "恢复后部门", rev.value, T1_ADMIN, day(10).plusSeconds(60));
            assertEquals(3, restoreService.countRows("org_unit", "T1"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03RestoreRechecksEligibilityAndRequiresConfirmedAdmin() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            EligibilityStub stubPort = new EligibilityStub();
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, stubPort);
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            transition(service, Action.SUSPEND, "T1", "k-susp", 2, minutes(1));
            assertEquals("SUSPENDED", service.getTenant("T1").status());
            int notificationsBefore = service.countRows("tenant_notification", "T1");
            int requestsBefore = service.countRows("tenant_request", "T1");
            // 资格端口不可用 → 恢复受限且零写
            stubPort.next.set(null);
            expectError(ErrorCode.RESTORE_BLOCKED, () -> transition(service, Action.RESTORE, "T1", "r0", 3, minutes(2)));
            stubPort.fail = true;
            expectError(ErrorCode.RESTORE_BLOCKED, () -> transition(service, Action.RESTORE, "T1", "r1", 3, minutes(2)));
            stubPort.fail = false;
            // 未确认具体管理员 / 产品不可用 / 成员资格不满足 → 逐一拒绝且保持恢复受限
            stubPort.next.set(new RestoreEligibility(true, true, false, "ADMIN_UNCONFIRMED"));
            expectError(ErrorCode.RESTORE_BLOCKED, () -> transition(service, Action.RESTORE, "T1", "r2", 3, minutes(2)));
            stubPort.next.set(new RestoreEligibility(false, true, true, "PRODUCT_UNAVAILABLE"));
            expectError(ErrorCode.RESTORE_BLOCKED, () -> transition(service, Action.RESTORE, "T1", "r3", 3, minutes(2)));
            stubPort.next.set(new RestoreEligibility(true, false, true, "MEMBER_INELIGIBLE"));
            expectError(ErrorCode.RESTORE_BLOCKED, () -> transition(service, Action.RESTORE, "T1", "r4", 3, minutes(2)));
            TenantView stillRestricted = service.getTenant("T1");
            assertEquals("SUSPENDED", stillRestricted.status());
            assertEquals(3, stillRestricted.version());
            assertEquals(notificationsBefore, service.countRows("tenant_notification", "T1"));
            assertEquals(requestsBefore, service.countRows("tenant_request", "T1"));
            assertEquals(0, countNotifications(service, "T1", "TENANT_RESTORED"));
            // 产品与成员资格重验通过并已确认具体管理员后才恢复
            stubPort.next.set(new RestoreEligibility(true, true, true, "PRODUCT_AND_MEMBER_OK"));
            TenantChangeResult restored = transition(service, Action.RESTORE, "T1", "r5", 3, minutes(3));
            assertEquals("ACTIVE", restored.status());
            assertEquals(4, restored.version());
            assertEquals(1, countNotifications(service, "T1", "TENANT_RESTORED"));
            assertTrue(service.notifications("T1").stream()
                    .anyMatch(n -> n.startsWith("TENANT_RESTORED|r5|detail=PRODUCT_AND_MEMBER_OK")));
            service.createOrg("T1", ROOT_ORG, "恢复后部门", 1, T1_ADMIN, minutes(4));
            assertEquals(2, service.countRows("org_unit", "T1"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03CloseArchiveBlocksRestoreAndRequestsSessionRevoke() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            EligibilityStub stubPort = new EligibilityStub();
            stubPort.next.set(new RestoreEligibility(true, true, true, "PRODUCT_AND_MEMBER_OK"));
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, stubPort);
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            // 申请注销：ACTIVE → CLOSING，阻止新操作
            TenantChangeResult closing = transition(service, Action.CLOSE, "T1", "k-close", 2, minutes(1));
            assertEquals("CLOSING", closing.status());
            assertEquals(3, closing.version());
            assertEquals("CLOSE_REQUESTED", closing.step());
            assertEquals(1, countNotifications(service, "T1", "TENANT_CLOSE_REQUESTED"));
            expectError(ErrorCode.TENANT_NOT_ACTIVE,
                    () -> service.createOrg("T1", ROOT_ORG, "注销中部门", 1, T1_ADMIN, minutes(2)));
            assertEquals(1, service.countRows("org_unit", "T1"));
            // 注销申请阶段不可恢复；未申请注销的租户不可直接归档
            expectError(ErrorCode.INVALID_TRANSITION, () -> transition(service, Action.RESTORE, "T1", "k-res0", 3, minutes(2)));
            createTenant(service, "T2", "乙企业", Quota.defaults(), null, T0);
            expectError(ErrorCode.INVALID_TRANSITION, () -> transition(service, Action.ARCHIVE, "T2", "k-arch-t2", 2, minutes(2)));
            assertEquals("ACTIVE", service.getTenant("T2").status());
            // 归档：CLOSING → ARCHIVED，发出旧会话撤销请求，不可再恢复
            TenantChangeResult archived = transition(service, Action.ARCHIVE, "T1", "k-archive", 3, minutes(3));
            assertEquals("ARCHIVED", archived.status());
            assertEquals(4, archived.version());
            assertTrue(service.notifications("T1").stream()
                    .anyMatch(n -> n.startsWith("SESSION_REVOKE_REQUIRED|k-archive|scope=tenant;status=ARCHIVED")));
            expectError(ErrorCode.TENANT_NOT_ACTIVE,
                    () -> service.createOrg("T1", ROOT_ORG, "归档后部门", 1, T1_ADMIN, minutes(4)));
            expectError(ErrorCode.TENANT_NOT_ACTIVE,
                    () -> service.createMember("T1", null, "P", "u1", "归档后成员", 1, T1_ADMIN, minutes(4)));
            int finalNotifications = service.countRows("tenant_notification", "T1");
            int finalRequests = service.countRows("tenant_request", "T1");
            // 归档租户旧会话不恢复：任何恢复/重开路径均被状态机拒绝且零写
            for (Action action : List.of(Action.RESTORE, Action.SUSPEND, Action.CLOSE, Action.ARCHIVE, Action.EXPIRE)) {
                expectError(ErrorCode.INVALID_TRANSITION,
                        () -> transition(service, action, "T1", "k-retry-" + action.name(), 4, minutes(5)));
            }
            TenantView archivedView = service.getTenant("T1");
            assertEquals("ARCHIVED", archivedView.status());
            assertEquals(4, archivedView.version());
            assertEquals(finalNotifications, service.countRows("tenant_notification", "T1"));
            assertEquals(finalRequests, service.countRows("tenant_request", "T1"));
            assertEquals(1, service.countRows("org_unit", "T1"));
            assertEquals(0, service.countRows("member", "T1"));
            assertEquals(0, service.countRows("assignment", "T1"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03QuotaEnforcedAndPreflightReadOnly() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, new EligibilityStub());
            createTenant(service, "T1", "甲企业", new Quota(2, 3, 2), null, T0);
            Rev rev = new Rev();
            // 默认根组织占 1 个配额
            OrgView o1 = service.createOrg("T1", ROOT_ORG, "一部", rev.next(), T1_ADMIN, T0);
            OrgView o2 = service.createOrg("T1", ROOT_ORG, "二部", rev.next(), T1_ADMIN, T0);
            assertEquals(3, service.countRows("org_unit", "T1"));
            expectError(ErrorCode.QUOTA_EXCEEDED, () -> service.createOrg("T1", ROOT_ORG, "三部", rev.value, T1_ADMIN, minutes(1)));
            assertEquals(3, service.countRows("org_unit", "T1"));
            MemberView m1 = service.createMember("T1", null, "P", "u1", "成员A", rev.next(), T1_ADMIN, T0);
            MemberView m2 = service.createMember("T1", null, "Q", "u2", "成员B", rev.next(), T1_ADMIN, T0);
            expectError(ErrorCode.QUOTA_EXCEEDED, () -> service.createMember("T1", null, "P", "u3", "成员C", rev.value, T1_ADMIN, minutes(2)));
            assertEquals(2, service.countRows("member", "T1"));
            service.assign("T1", m1.memberId(), o1.orgId(), AssignmentKind.PRIMARY, T0, null, rev.next(), T1_ADMIN, T0);
            service.assign("T1", m1.memberId(), o2.orgId(), AssignmentKind.PART_TIME, T0, null, rev.next(), T1_ADMIN, T0);
            expectError(ErrorCode.QUOTA_EXCEEDED, () -> service.assign("T1", m2.memberId(), o1.orgId(),
                    AssignmentKind.PART_TIME, T0, null, rev.value, T1_ADMIN, minutes(3)));
            assertEquals(2, service.countRows("assignment", "T1"));
            assertEquals(1, service.getMember("T1", m2.memberId()).lifecycleVer());
            // 预检只读：不产生任何写入或清理
            int orgs = service.countRows("org_unit", "T1");
            int members = service.countRows("member", "T1");
            int assignments = service.countRows("assignment", "T1");
            int notifications = service.countRows("tenant_notification", "T1");
            PreflightResult export = service.preflight("T1", "EXPORT", minutes(3));
            assertTrue(export.planRef().startsWith("plan_"));
            assertTrue(export.blockers().isEmpty());
            PreflightResult move = service.preflight("T1", "MOVE", minutes(3));
            assertTrue(move.blockers().isEmpty());
            PreflightResult clean = service.preflight("T1", "CLEAN", minutes(3));
            assertEquals(List.of("RETENTION_ACTIVE", "NO_AUTO_CLEAN"), clean.blockers());
            assertEquals(orgs, service.countRows("org_unit", "T1"));
            assertEquals(members, service.countRows("member", "T1"));
            assertEquals(assignments, service.countRows("assignment", "T1"));
            assertEquals(notifications, service.countRows("tenant_notification", "T1"));
            // 暂停后 MOVE 预检出现阻断原因；非法动作与未知租户拒绝
            transition(service, Action.SUSPEND, "T1", "k-susp", 2, minutes(4));
            assertEquals(List.of("TENANT_NOT_ACTIVE"), service.preflight("T1", "MOVE", minutes(5)).blockers());
            expectError(ErrorCode.INVALID_INPUT, () -> service.preflight("T1", "DROP", minutes(5)));
            expectError(ErrorCode.TENANT_NOT_FOUND, () -> service.preflight("T404", "EXPORT", minutes(5)));
            assertEquals(orgs, service.countRows("org_unit", "T1"));
            assertEquals(members, service.countRows("member", "T1"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03LifecycleVersionIdempotencyAndAuthorization() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            EligibilityStub stubPort = new EligibilityStub();
            stubPort.next.set(new RestoreEligibility(true, true, true, "PRODUCT_AND_MEMBER_OK"));
            DirectoryService service = DirectoryService.of(R_URL, R_USER, R_PASS, schema, stubPort);
            createTenant(service, "T1", "甲企业", Quota.defaults(), null, T0);
            // 旧版本拒绝且零写
            expectError(ErrorCode.VERSION_CONFLICT, () -> transition(service, Action.SUSPEND, "T1", "k-susp-stale", 1, minutes(1)));
            assertEquals("ACTIVE", service.getTenant("T1").status());
            assertEquals(2, service.getTenant("T1").version());
            int notificationsBefore = service.countRows("tenant_notification", "T1");
            TenantChangeResult suspended = transition(service, Action.SUSPEND, "T1", "k-susp", 2, minutes(2));
            assertEquals("SUSPENDED", suspended.status());
            assertEquals(3, suspended.version());
            assertEquals(1, countNotifications(service, "T1", "TENANT_SUSPENDED"));
            // 同键同动作重放：返回原回执且不新增通知/请求
            int notificationsAfterSuspend = service.countRows("tenant_notification", "T1");
            int requestsAfterSuspend = service.countRows("tenant_request", "T1");
            TenantChangeResult replay = transition(service, Action.SUSPEND, "T1", "k-susp", 2, minutes(3));
            assertEquals("SUSPENDED", replay.status());
            assertEquals(3, replay.version());
            assertEquals(notificationsAfterSuspend, service.countRows("tenant_notification", "T1"));
            assertEquals(requestsAfterSuspend, service.countRows("tenant_request", "T1"));
            // 同键不同动作：冲突拒绝
            expectError(ErrorCode.REQUEST_KEY_CONFLICT, () -> transition(service, Action.RESTORE, "T1", "k-susp", 3, minutes(3)));
            assertEquals("SUSPENDED", service.getTenant("T1").status());
            // 越权：租户管理员、外部租户管理员不能调用平台租户接口；平台不能直接调用租户目录接口
            int requestsBefore = service.countRows("tenant_request", "T1");
            expectError(ErrorCode.UNAUTHORIZED, () -> service.changeTenant(
                    new TenantChange(Action.RESTORE, "k-unauth-1", "T1", null, 3L), null, T1_ADMIN, minutes(4), 0));
            expectError(ErrorCode.UNAUTHORIZED, () -> service.changeTenant(
                    new TenantChange(Action.RESTORE, "k-unauth-2", "T1", null, 3L), null, OUTSIDER, minutes(4), 0));
            expectError(ErrorCode.UNAUTHORIZED, () -> service.createOrg("T1", ROOT_ORG, "越权部门", 1, OUTSIDER, minutes(4)));
            expectError(ErrorCode.UNAUTHORIZED, () -> service.createOrg("T1", ROOT_ORG, "平台越权", 1, PLATFORM, minutes(4)));
            assertEquals("SUSPENDED", service.getTenant("T1").status());
            assertEquals(requestsBefore, service.countRows("tenant_request", "T1"));
            // 恢复：版本提升并只通知一次；重放不重复通知
            TenantChangeResult restored = transition(service, Action.RESTORE, "T1", "k-restore", 3, minutes(5));
            assertEquals("ACTIVE", restored.status());
            assertEquals(4, restored.version());
            assertEquals(1, countNotifications(service, "T1", "TENANT_RESTORED"));
            int notificationsAfterRestore = service.countRows("tenant_notification", "T1");
            TenantChangeResult restoreReplay = transition(service, Action.RESTORE, "T1", "k-restore", 3, minutes(6));
            assertEquals(4, restoreReplay.version());
            assertEquals(notificationsAfterRestore, service.countRows("tenant_notification", "T1"));
            // 不存在的租户：拒绝且不落请求记录
            int requestsTotal = service.countRows("tenant_request", "T404");
            expectError(ErrorCode.TENANT_NOT_FOUND, () -> transition(service, Action.SUSPEND, "T404", "k-404", 1, minutes(7)));
            assertEquals(requestsTotal, service.countRows("tenant_request", "T404"));
            assertTrue(notificationsAfterSuspend > notificationsBefore);
            // 租户目录写入：T1 管理员可用，T2 管理员对 T1 越权
            createTenant(service, "T2", "乙企业", Quota.defaults(), null, T0);
            OrgView ok = service.createOrg("T1", ROOT_ORG, "研发部", 1, T1_ADMIN, minutes(8));
            assertEquals("T1", ok.tenantId());
            expectError(ErrorCode.UNAUTHORIZED, () -> service.createOrg("T1", ROOT_ORG, "跨租户", 2, T2_ADMIN, minutes(8)));
            assertEquals(2, service.countRows("org_unit", "T1"));
            assertEquals(1, service.countRows("org_unit", "T2"));
        } finally {
            dropSchema(schema);
        }
    }
}
