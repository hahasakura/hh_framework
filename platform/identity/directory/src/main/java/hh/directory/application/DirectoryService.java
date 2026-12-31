package hh.directory.application;

import hh.directory.domain.Membership;
import hh.directory.domain.OrganizationTree;
import hh.directory.domain.TenantLifecycle;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.TreeSet;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * P03 BC-003 租户组织应用服务：租户生命周期、幂等开通、配额、部门树、成员与任职（PostgreSQL 权威状态）。
 *
 * <p>租户开通以（租户 + 请求键）去重并分步入账：每步独立事务持久化进度，中断后 RETRY 只补未完成步骤，
 * 默认角色请求与管理员绑定请求各仅生成一次；目录写入仅在本租户 ACTIVE 时放行，暂停/到期/注销/归档阻断新操作；
 * 恢复须重验产品与成员资格并确认具体管理员，归档后不可恢复；所有目录写入以目录版本做乐观并发，
 * 组织移动先锁租户与树再环检测，调岗锁定成员后关旧主职再开新主职；任何拒绝零写入；不自动清理客户数据。
 */
public final class DirectoryService {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");
    private static final Pattern KEY = Pattern.compile("^[A-Za-z0-9_.-]{1,64}$");
    private static final List<String> PROVISION_STEPS = List.of(
            "DEFAULT_ORG", "DEFAULT_ROLES_REQUEST", "ADMIN_BIND_REQUEST", "ACTIVATED");
    private static final Set<String> TABLES = Set.of("tenant", "tenant_request", "tenant_provision_step",
            "tenant_notification", "org_unit", "member", "assignment", "directory_revision");
    private static final String ROOT_ORG_ID = "org_root";

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;
    private final RestoreEligibilityPort eligibilityPort;

    private DirectoryService(String jdbcUrl, String user, String password, String schema,
                             RestoreEligibilityPort eligibilityPort) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "jdbc credentials required");
        }
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
        this.eligibilityPort = eligibilityPort;
    }

    /** 装配入口：恢复资格核验端口由运行壳注入（产品与成员资格，P05/P14 后续复验实际授予与会话）。 */
    public static DirectoryService of(String jdbcUrl, String user, String password, String schema,
                                      RestoreEligibilityPort eligibilityPort) {
        return new DirectoryService(jdbcUrl, user, password, schema, eligibilityPort);
    }

    // ---------- 对外类型 ----------

    public enum ErrorCode {
        INVALID_INPUT, UNAUTHORIZED, TENANT_NOT_FOUND, TENANT_EXISTS, REQUEST_KEY_CONFLICT, VERSION_CONFLICT,
        INVALID_TRANSITION, RESTORE_BLOCKED, TENANT_NOT_ACTIVE, QUOTA_EXCEEDED, FORGED_MEMBER, MEMBER_NOT_FOUND,
        MEMBER_DISABLED, ORG_NOT_FOUND, CROSS_TENANT, CYCLE, PRIMARY_OVERLAP, ASSIGNMENT_EXPIRED, ALREADY_EXISTS
    }

    public static final class DirectoryException extends RuntimeException {
        private final ErrorCode errorCode;

        public DirectoryException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** 调用方：平台身份（tenant:manage）或本租户组织管理身份（directory:manage）。 */
    public record Caller(String id, String tenantId, boolean platform, Set<String> actions) {
        public static Caller platform(String id, String... actions) {
            return new Caller(id, "", true, Set.of(actions));
        }

        public static Caller tenantAdmin(String id, String tenantId, String... actions) {
            return new Caller(id, tenantId, false, Set.of(actions));
        }
    }

    /** 恢复资格核验端口：产品可用、成员资格、管理员确认（具体人）三者均满足才允许恢复。 */
    public interface RestoreEligibilityPort {
        RestoreEligibility check(String tenantId, Instant now);
    }

    public record RestoreEligibility(boolean productOk, boolean memberOk, boolean adminConfirmed, String detail) {
    }

    public record TenantSeed(String tenantId, String name, TenantLifecycle.Quota quota, Instant expiresAt,
                             String adminSubject) {
    }

    public record TenantChange(TenantLifecycle.Action action, String requestKey, String tenantId, String name,
                               Long expectedVersion) {
    }

    public record TenantChangeResult(String tenantId, String status, long version, String step, String requestKey) {
    }

    public record TenantView(String tenantId, String name, String status, long version, String step,
                             TenantLifecycle.Quota quota, Instant expiresAt, String adminSubject, Instant createdAt,
                             Instant updatedAt) {
    }

    public record OrgView(String orgId, String tenantId, String parentId, String name, long version) {
    }

    public record MemberView(String memberId, String tenantId, String poolId, String principalId, String displayName,
                             String status, long lifecycleVer) {
    }

    public record AssignmentView(String assignmentId, String tenantId, String memberId, String orgId, String kind,
                                 Instant from, Instant until) {
    }

    public record PreflightResult(String planRef, List<String> blockers) {
    }

    // ---------- 租户生命周期与幂等开通 ----------

    /**
     * 租户变更入口（API-014 等价）：CREATE/RETRY 走分步开通（maxSteps 控制本次最多推进的新步骤数，用于中断恢复）；
     * SUSPEND/EXPIRE/RESTORE/CLOSE/ARCHIVE/ACTIVATE 在同一事务校验版本与状态机并记录模块通知；
     * 请求键去重：同键同目标返回原回执不再写入，同键不同目标拒绝。
     */
    public TenantChangeResult changeTenant(TenantChange change, TenantSeed seed, Caller caller, Instant now,
                                           int maxSteps) {
        requirePlatform(caller);
        if (change == null || change.action() == null || change.tenantId() == null
                || change.tenantId().isBlank() || change.requestKey() == null
                || !KEY.matcher(change.requestKey()).matches()) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "action, tenantId and requestKey required");
        }
        if (maxSteps < 0) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "maxSteps must be >= 0");
        }
        final String tenantId = change.tenantId();
        final String requestKey = change.requestKey();
        final TenantLifecycle.Action action = change.action();
        final String name = change.name() != null ? change.name() : (seed != null ? seed.name() : null);
        final Long expectedVersion = change.expectedVersion();
        TenantChangeResult direct = tx(connection -> {
            RequestRow existing = selectRequest(connection, requestKey);
            if (existing != null) {
                if (!existing.tenantId.equals(tenantId)) {
                    throw new DirectoryException(ErrorCode.REQUEST_KEY_CONFLICT, "request key bound to another tenant");
                }
                if (action == TenantLifecycle.Action.RETRY) {
                    return null;
                }
                if (!existing.action.equals(action.name())) {
                    throw new DirectoryException(ErrorCode.REQUEST_KEY_CONFLICT, "request key bound to another action");
                }
                TenantRow current = selectTenant(connection, tenantId);
                if (current == null) {
                    throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant not found");
                }
                return receipt(current, requestKey);
            }
            if (action == TenantLifecycle.Action.CREATE) {
                if (seed == null || name == null || name.isBlank() || seed.adminSubject() == null
                        || seed.adminSubject().isBlank() || seed.quota() == null) {
                    throw new DirectoryException(ErrorCode.INVALID_INPUT, "seed with name, quota and adminSubject required");
                }
                if (selectTenant(connection, tenantId) != null) {
                    throw new DirectoryException(ErrorCode.TENANT_EXISTS, "tenant already exists");
                }
                TenantLifecycle.Status initial = TenantLifecycle.next(null, TenantLifecycle.Action.CREATE);
                try (PreparedStatement insert = connection.prepareStatement(
                        "INSERT INTO " + table("tenant") + " (tenant_id, name, status, version, step, quota_members, "
                                + "quota_orgs, quota_assignments, expires_at, admin_subject, created_at, updated_at) "
                                + "VALUES (?, ?, ?, 1, 'REQUESTED', ?, ?, ?, ?, ?, ?, ?)")) {
                    insert.setString(1, tenantId);
                    insert.setString(2, name);
                    insert.setString(3, initial.name());
                    insert.setInt(4, seed.quota().maxMembers());
                    insert.setInt(5, seed.quota().maxOrgs());
                    insert.setInt(6, seed.quota().maxAssignments());
                    if (seed.expiresAt() == null) {
                        insert.setNull(7, Types.TIMESTAMP_WITH_TIMEZONE);
                    } else {
                        insert.setTimestamp(7, Timestamp.from(seed.expiresAt()));
                    }
                    insert.setString(8, seed.adminSubject());
                    insert.setTimestamp(9, Timestamp.from(now));
                    insert.setTimestamp(10, Timestamp.from(now));
                    insert.executeUpdate();
                }
                try (PreparedStatement insert = connection.prepareStatement(
                        "INSERT INTO " + table("directory_revision") + " (tenant_id, version) VALUES (?, 1)")) {
                    insert.setString(1, tenantId);
                    insert.executeUpdate();
                }
                markStep(connection, tenantId, "TENANT_STORED", requestKey, now);
                notifyModule(connection, tenantId, "TENANT_CREATED", requestKey, "name=" + name, now);
                insertRequest(connection, requestKey, tenantId, action.name(), initial.name(), "REQUESTED", 1L, now);
                return null;
            }
            if (action == TenantLifecycle.Action.RETRY) {
                TenantRow current = lockTenant(connection, tenantId);
                if (current == null) {
                    throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant not found");
                }
                if (current.status != TenantLifecycle.Status.PREPARING && current.status != TenantLifecycle.Status.ACTIVE) {
                    throw new DirectoryException(ErrorCode.INVALID_TRANSITION, "retry requires PREPARING or ACTIVE");
                }
                insertRequest(connection, requestKey, tenantId, action.name(), current.status.name(), current.step,
                        current.version, now);
                return null;
            }
            TenantRow current = lockTenant(connection, tenantId);
            if (current == null) {
                throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant not found");
            }
            if (expectedVersion == null || expectedVersion != current.version) {
                throw new DirectoryException(ErrorCode.VERSION_CONFLICT, "tenant version conflict");
            }
            if (action == TenantLifecycle.Action.EXPIRE
                    && (current.expiresAt == null || now.isBefore(current.expiresAt))) {
                throw new DirectoryException(ErrorCode.INVALID_TRANSITION, "tenant not yet expired");
            }
            TenantLifecycle.Status next;
            try {
                next = TenantLifecycle.next(current.status, action);
            } catch (Membership.RuleException rule) {
                throw mapRule(rule);
            }
            String step;
            String eventType;
            String payload = "-";
            switch (action) {
                case SUSPEND -> {
                    step = "SUSPENDED";
                    eventType = "TENANT_SUSPENDED";
                }
                case EXPIRE -> {
                    step = "EXPIRED";
                    eventType = "TENANT_EXPIRED";
                }
                case RESTORE -> {
                    RestoreEligibility eligibility = readEligibility(tenantId, now);
                    if (eligibility == null || !eligibility.productOk() || !eligibility.memberOk()
                            || !eligibility.adminConfirmed()) {
                        throw new DirectoryException(ErrorCode.RESTORE_BLOCKED,
                                "restore requires product, member and confirmed admin eligibility");
                    }
                    step = "ACTIVATED";
                    eventType = "TENANT_RESTORED";
                    payload = "detail=" + safeCode(eligibility.detail());
                }
                case CLOSE -> {
                    step = "CLOSE_REQUESTED";
                    eventType = "TENANT_CLOSE_REQUESTED";
                }
                case ARCHIVE -> {
                    step = "ARCHIVED";
                    eventType = "TENANT_ARCHIVED";
                }
                case ACTIVATE -> {
                    step = "ACTIVATED";
                    eventType = "TENANT_ACTIVATED";
                }
                default -> throw new DirectoryException(ErrorCode.INVALID_INPUT, "unsupported action");
            }
            long newVersion = current.version + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("tenant") + " SET status = ?, version = ?, step = ?, updated_at = ? "
                            + "WHERE tenant_id = ?")) {
                update.setString(1, next.name());
                update.setLong(2, newVersion);
                update.setString(3, step);
                update.setTimestamp(4, Timestamp.from(now));
                update.setString(5, tenantId);
                update.executeUpdate();
            }
            notifyModule(connection, tenantId, eventType, requestKey, payload, now);
            if (action == TenantLifecycle.Action.ARCHIVE) {
                // 归档租户旧会话不恢复：发出会话撤销请求（实际撤销由 P14 消费）
                notifyModule(connection, tenantId, "SESSION_REVOKE_REQUIRED", requestKey,
                        "scope=tenant;status=ARCHIVED", now);
            }
            insertRequest(connection, requestKey, tenantId, action.name(), next.name(), step, newVersion, now);
            TenantRow updated = selectTenant(connection, tenantId);
            return receipt(updated, requestKey);
        });
        if (direct != null) {
            return direct;
        }
        // 分步开通：每个步骤独立事务入账；中断后重试只补未完成步骤
        runProvisioning(tenantId, requestKey, maxSteps, now);
        return tx(connection -> {
            TenantRow current = selectTenant(connection, tenantId);
            if (current == null) {
                throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant not found");
            }
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("tenant_request") + " SET status = ?, step = ?, version = ? WHERE request_key = ?")) {
                update.setString(1, current.status.name());
                update.setString(2, current.step);
                update.setLong(3, current.version);
                update.setString(4, requestKey);
                update.executeUpdate();
            }
            return receipt(current, requestKey);
        });
    }

    private void runProvisioning(String tenantId, String requestKey, int maxSteps, Instant now) {
        int executed = 0;
        while (executed < maxSteps) {
            boolean progressed = tx(connection -> {
                TenantRow tenant = lockTenant(connection, tenantId);
                if (tenant == null) {
                    throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant not found");
                }
                if (tenant.status != TenantLifecycle.Status.PREPARING) {
                    return Boolean.FALSE;
                }
                for (String step : PROVISION_STEPS) {
                    if (stepDone(connection, tenantId, step)) {
                        continue;
                    }
                    switch (step) {
                        case "DEFAULT_ORG" -> {
                            try (PreparedStatement insert = connection.prepareStatement(
                                    "INSERT INTO " + table("org_unit") + " (tenant_id, org_id, parent_id, name, version, "
                                            + "created_at, updated_at) VALUES (?, ?, NULL, '组织机构', 1, ?, ?)")) {
                                insert.setString(1, tenantId);
                                insert.setString(2, ROOT_ORG_ID);
                                insert.setTimestamp(3, Timestamp.from(now));
                                insert.setTimestamp(4, Timestamp.from(now));
                                insert.executeUpdate();
                            }
                            notifyModule(connection, tenantId, "DEFAULT_ORG_CREATED", requestKey,
                                    "org=" + ROOT_ORG_ID, now);
                            updateTenantStep(connection, tenantId, tenant.version, "DEFAULT_ORG", null, now);
                        }
                        case "DEFAULT_ROLES_REQUEST" -> {
                            notifyModule(connection, tenantId, "DEFAULT_ROLES_REQUEST", requestKey,
                                    "roles=tenant-admin,tenant-member", now);
                            updateTenantStep(connection, tenantId, tenant.version, "DEFAULT_ROLES_REQUEST", null, now);
                        }
                        case "ADMIN_BIND_REQUEST" -> {
                            notifyModule(connection, tenantId, "ADMIN_BIND_REQUEST", requestKey,
                                    "subject=" + tenant.adminSubject + ";role=tenant-admin", now);
                            updateTenantStep(connection, tenantId, tenant.version, "ADMIN_BIND_REQUEST", null, now);
                        }
                        case "ACTIVATED" -> {
                            updateTenantStep(connection, tenantId, tenant.version, "ACTIVATED",
                                    TenantLifecycle.Status.ACTIVE, now);
                            notifyModule(connection, tenantId, "TENANT_ACTIVATED", requestKey,
                                    "version=" + (tenant.version + 1), now);
                        }
                        default -> throw new DirectoryException(ErrorCode.INVALID_INPUT, "unknown step");
                    }
                    markStep(connection, tenantId, step, requestKey, now);
                    return Boolean.TRUE;
                }
                return Boolean.FALSE;
            });
            if (!progressed) {
                break;
            }
            executed++;
        }
    }

    private void updateTenantStep(Connection connection, String tenantId, long currentVersion, String step,
                                  TenantLifecycle.Status status, Instant now) throws SQLException {
        if (status == null) {
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("tenant") + " SET step = ?, updated_at = ? WHERE tenant_id = ?")) {
                update.setString(1, step);
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, tenantId);
                update.executeUpdate();
            }
            return;
        }
        try (PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table("tenant") + " SET step = ?, status = ?, version = ?, updated_at = ? "
                        + "WHERE tenant_id = ?")) {
            update.setString(1, step);
            update.setString(2, status.name());
            update.setLong(3, currentVersion + 1);
            update.setTimestamp(4, Timestamp.from(now));
            update.setString(5, tenantId);
            update.executeUpdate();
        }
    }

    private RestoreEligibility readEligibility(String tenantId, Instant now) {
        if (eligibilityPort == null) {
            return null;
        }
        try {
            return eligibilityPort.check(tenantId, now);
        } catch (RuntimeException failure) {
            return null;
        }
    }

    // ---------- 组织树 ----------

    /** 新建部门（API-016 等价）：租户须 ACTIVE、目录版本匹配、配额与同父同名校验；跨租户父节点拒绝。 */
    public OrgView createOrg(String tenantId, String parentId, String name, long expectedVersion, Caller caller,
                             Instant now) {
        requireTenantAdmin(caller, tenantId);
        if (parentId == null || parentId.isBlank() || name == null || name.isBlank()) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "parentId and name required");
        }
        return tx(connection -> {
            TenantRow tenant = lockOperationalTenant(connection, tenantId, expectedVersion);
            OrgRow parent = orgRow(connection, tenantId, parentId);
            if (parent == null) {
                if (orgExistsInOtherTenant(connection, tenantId, parentId)) {
                    throw new DirectoryException(ErrorCode.CROSS_TENANT, "parent belongs to another tenant");
                }
                throw new DirectoryException(ErrorCode.ORG_NOT_FOUND, "parent not found");
            }
            if (orgNameExists(connection, tenantId, parentId, name)) {
                throw new DirectoryException(ErrorCode.ALREADY_EXISTS, "org name exists under parent");
            }
            if (count(connection, "org_unit", tenantId) >= tenant.quota.maxOrgs()) {
                throw new DirectoryException(ErrorCode.QUOTA_EXCEEDED, "org quota exceeded");
            }
            String orgId = "org_" + shortId();
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + table("org_unit") + " (tenant_id, org_id, parent_id, name, version, created_at, "
                            + "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)")) {
                insert.setString(1, tenantId);
                insert.setString(2, orgId);
                insert.setString(3, parentId);
                insert.setString(4, name);
                insert.setTimestamp(5, Timestamp.from(now));
                insert.setTimestamp(6, Timestamp.from(now));
                insert.executeUpdate();
            }
            bumpRevision(connection, tenantId, now);
            return new OrgView(orgId, tenantId, parentId, name, 1L);
        });
    }

    /**
     * 移动部门（OrganizationTree.move 等价）：锁租户与整棵树后做环检测；跨租户、循环或版本冲突均零写入。
     * 并发互换父级时后执行一方因环检测被拒绝，树保持无环。
     */
    public OrgView moveOrg(String tenantId, String orgId, String newParentId, long expectedVersion, Caller caller,
                           Instant now) {
        requireTenantAdmin(caller, tenantId);
        if (orgId == null || orgId.isBlank() || newParentId == null || newParentId.isBlank()) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "orgId and newParentId required");
        }
        return tx(connection -> {
            lockOperationalTenant(connection, tenantId, expectedVersion);
            Map<String, OrganizationTree.Node> nodes = lockTree(connection, tenantId);
            if (!nodes.containsKey(orgId)) {
                if (orgExistsInOtherTenant(connection, tenantId, orgId)) {
                    throw new DirectoryException(ErrorCode.CROSS_TENANT, "org belongs to another tenant");
                }
                throw new DirectoryException(ErrorCode.ORG_NOT_FOUND, "org not found");
            }
            if (!nodes.containsKey(newParentId)) {
                if (orgExistsInOtherTenant(connection, tenantId, newParentId)) {
                    throw new DirectoryException(ErrorCode.CROSS_TENANT, "parent belongs to another tenant");
                }
                throw new DirectoryException(ErrorCode.ORG_NOT_FOUND, "parent not found");
            }
            OrganizationTree.Node moved;
            try {
                moved = OrganizationTree.move(nodes, tenantId, orgId, newParentId, nodes.get(orgId).version());
            } catch (Membership.RuleException rule) {
                throw mapRule(rule);
            }
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("org_unit") + " SET parent_id = ?, version = ?, updated_at = ? "
                            + "WHERE tenant_id = ? AND org_id = ?")) {
                update.setString(1, moved.parentId());
                update.setLong(2, moved.version());
                update.setTimestamp(3, Timestamp.from(now));
                update.setString(4, tenantId);
                update.setString(5, orgId);
                update.executeUpdate();
            }
            bumpRevision(connection, tenantId, now);
            return new OrgView(moved.orgId(), moved.tenantId(), moved.parentId(), moved.name(), moved.version());
        });
    }

    /** 子树集合（含自身），基于最新父链计算；跨租户节点拒绝。 */
    public List<String> subtree(String tenantId, String orgId) {
        return tx(connection -> {
            Map<String, OrganizationTree.Node> nodes = loadTree(connection, tenantId);
            if (!nodes.containsKey(orgId)) {
                if (orgExistsInOtherTenant(connection, tenantId, orgId)) {
                    throw new DirectoryException(ErrorCode.CROSS_TENANT, "org belongs to another tenant");
                }
                throw new DirectoryException(ErrorCode.ORG_NOT_FOUND, "org not found");
            }
            return new ArrayList<>(OrganizationTree.subtree(nodes, tenantId, orgId));
        });
    }

    // ---------- 成员、任职与调岗停用 ----------

    /** 新建成员（API-017 等价）：不复制账号，仅引用池与主体；客户端伪造/不匹配的成员标识拒绝。 */
    public MemberView createMember(String tenantId, String requestedMemberId, String poolId, String principalId,
                                   String displayName, long expectedVersion, Caller caller, Instant now) {
        requireTenantAdmin(caller, tenantId);
        if (poolId == null || poolId.isBlank() || principalId == null || principalId.isBlank()
                || displayName == null || displayName.isBlank()) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "poolId, principalId and displayName required");
        }
        Membership.SubjectRef subject;
        try {
            subject = new Membership.SubjectRef(poolId, principalId);
        } catch (Membership.RuleException rule) {
            throw mapRule(rule);
        }
        String derived = Membership.memberId(tenantId, subject);
        if (requestedMemberId != null && !derived.equals(requestedMemberId)) {
            throw new DirectoryException(ErrorCode.FORGED_MEMBER, "member id does not match tenant subject");
        }
        return tx(connection -> {
            TenantRow tenant = lockOperationalTenant(connection, tenantId, expectedVersion);
            if (memberRow(connection, tenantId, derived, false) != null) {
                throw new DirectoryException(ErrorCode.ALREADY_EXISTS, "member already exists");
            }
            if (count(connection, "member", tenantId) >= tenant.quota.maxMembers()) {
                throw new DirectoryException(ErrorCode.QUOTA_EXCEEDED, "member quota exceeded");
            }
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + table("member") + " (tenant_id, member_id, pool_id, principal_id, display_name, "
                            + "status, lifecycle_ver, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'ACTIVE', 1, ?, ?)")) {
                insert.setString(1, tenantId);
                insert.setString(2, derived);
                insert.setString(3, poolId);
                insert.setString(4, principalId);
                insert.setString(5, displayName);
                insert.setTimestamp(6, Timestamp.from(now));
                insert.setTimestamp(7, Timestamp.from(now));
                insert.executeUpdate();
            }
            bumpRevision(connection, tenantId, now);
            return new MemberView(derived, tenantId, poolId, principalId, displayName, "ACTIVE", 1L);
        });
    }

    /**
     * 授予任职（API-018 等价）：成员须存在且 ACTIVE；组织须同租户；时间窗口合法且未失效；
     * 主职区间不重叠；成功后提升成员 lifecycle_ver。任何拒绝零写入。
     */
    public AssignmentView assign(String tenantId, String memberId, String orgId, Membership.AssignmentKind kind,
                                 Instant from, Instant until, long expectedVersion, Caller caller, Instant now) {
        requireTenantAdmin(caller, tenantId);
        if (memberId == null || memberId.isBlank() || orgId == null || orgId.isBlank() || kind == null || from == null) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "memberId, orgId, kind and from required");
        }
        return tx(connection -> {
            TenantRow tenant = lockOperationalTenant(connection, tenantId, expectedVersion);
            MemberRow row = memberRow(connection, tenantId, memberId, true);
            if (row == null) {
                throw new DirectoryException(ErrorCode.MEMBER_NOT_FOUND, "member not found in tenant");
            }
            requireOrgInTenant(connection, tenantId, orgId);
            if (until != null && !until.isAfter(now)) {
                throw new DirectoryException(ErrorCode.ASSIGNMENT_EXPIRED, "assignment window already expired");
            }
            Membership.AssignmentInterval interval;
            try {
                interval = new Membership.AssignmentInterval(orgId, kind, from, until);
            } catch (Membership.RuleException rule) {
                throw mapRule(rule);
            }
            if (count(connection, "assignment", tenantId) >= tenant.quota.maxAssignments()) {
                throw new DirectoryException(ErrorCode.QUOTA_EXCEEDED, "assignment quota exceeded");
            }
            Membership.Member member = toMember(row, loadAssignments(connection, tenantId, memberId));
            Membership.Member updated;
            try {
                updated = Membership.assign(member, interval);
            } catch (Membership.RuleException rule) {
                throw mapRule(rule);
            }
            String assignmentId = "asg_" + shortId();
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + table("assignment") + " (tenant_id, assignment_id, member_id, org_id, kind, "
                            + "valid_from, valid_until, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")) {
                insert.setString(1, tenantId);
                insert.setString(2, assignmentId);
                insert.setString(3, memberId);
                insert.setString(4, orgId);
                insert.setString(5, kind.name());
                insert.setTimestamp(6, Timestamp.from(from));
                if (until == null) {
                    insert.setNull(7, Types.TIMESTAMP_WITH_TIMEZONE);
                } else {
                    insert.setTimestamp(7, Timestamp.from(until));
                }
                insert.setTimestamp(8, Timestamp.from(now));
                insert.executeUpdate();
            }
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("member") + " SET lifecycle_ver = ?, updated_at = ? WHERE tenant_id = ? AND member_id = ?")) {
                update.setLong(1, updated.lifecycleVer());
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, tenantId);
                update.setString(4, memberId);
                update.executeUpdate();
            }
            bumpRevision(connection, tenantId, now);
            return new AssignmentView(assignmentId, tenantId, memberId, orgId, kind.name(), from, until);
        });
    }

    /**
     * 调岗：锁定成员后在同一事务关闭旧主职（until=effectiveAt）并开启新主职（from=effectiveAt），
     * 提升一次 lifecycle_ver；无活动主职、同组织、跨租户、重叠均拒绝且零写入。
     */
    public MemberView transferPrimary(String tenantId, String memberId, String newOrgId, Instant effectiveAt,
                                      long expectedVersion, Caller caller, Instant now) {
        requireTenantAdmin(caller, tenantId);
        if (memberId == null || memberId.isBlank() || newOrgId == null || newOrgId.isBlank() || effectiveAt == null) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "memberId, newOrgId and effectiveAt required");
        }
        return tx(connection -> {
            lockOperationalTenant(connection, tenantId, expectedVersion);
            MemberRow row = memberRow(connection, tenantId, memberId, true);
            if (row == null) {
                throw new DirectoryException(ErrorCode.MEMBER_NOT_FOUND, "member not found in tenant");
            }
            requireOrgInTenant(connection, tenantId, newOrgId);
            List<AssignmentRow> currentRows = loadAssignments(connection, tenantId, memberId);
            Membership.Member member = toMember(row, currentRows);
            Membership.Member updated;
            try {
                updated = Membership.changePrimary(member, newOrgId, effectiveAt);
            } catch (Membership.RuleException rule) {
                throw mapRule(rule);
            }
            AssignmentRow activePrimary = null;
            for (AssignmentRow assignment : currentRows) {
                if ("PRIMARY".equals(assignment.kind) && !effectiveAt.isBefore(assignment.from)
                        && (assignment.until == null || effectiveAt.isBefore(assignment.until))) {
                    activePrimary = assignment;
                }
            }
            if (activePrimary == null) {
                throw new DirectoryException(ErrorCode.MEMBER_NOT_FOUND, "no active primary assignment");
            }
            if (activePrimary.from.isBefore(effectiveAt)) {
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE " + table("assignment") + " SET valid_until = ? WHERE tenant_id = ? AND assignment_id = ?")) {
                    update.setTimestamp(1, Timestamp.from(effectiveAt));
                    update.setString(2, tenantId);
                    update.setString(3, activePrimary.assignmentId);
                    update.executeUpdate();
                }
            } else {
                try (PreparedStatement delete = connection.prepareStatement(
                        "DELETE FROM " + table("assignment") + " WHERE tenant_id = ? AND assignment_id = ?")) {
                    delete.setString(1, tenantId);
                    delete.setString(2, activePrimary.assignmentId);
                    delete.executeUpdate();
                }
            }
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + table("assignment") + " (tenant_id, assignment_id, member_id, org_id, kind, "
                            + "valid_from, valid_until, created_at) VALUES (?, ?, ?, ?, 'PRIMARY', ?, NULL, ?)")) {
                insert.setString(1, tenantId);
                insert.setString(2, "asg_" + shortId());
                insert.setString(3, memberId);
                insert.setString(4, newOrgId);
                insert.setTimestamp(5, Timestamp.from(effectiveAt));
                insert.setTimestamp(6, Timestamp.from(now));
                insert.executeUpdate();
            }
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("member") + " SET lifecycle_ver = ?, updated_at = ? WHERE tenant_id = ? AND member_id = ?")) {
                update.setLong(1, updated.lifecycleVer());
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, tenantId);
                update.setString(4, memberId);
                update.executeUpdate();
            }
            bumpRevision(connection, tenantId, now);
            return memberView(updated, row.displayName);
        });
    }

    /** 停用成员：关闭/清理其任职并提升 lifecycle_ver；仅影响本租户成员，其他租户同主体成员不受影响。 */
    public MemberView dismissMember(String tenantId, String memberId, Instant at, long expectedVersion, Caller caller,
                                    Instant now) {
        requireTenantAdmin(caller, tenantId);
        if (memberId == null || memberId.isBlank() || at == null) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "memberId and at required");
        }
        return tx(connection -> {
            lockOperationalTenant(connection, tenantId, expectedVersion);
            MemberRow row = memberRow(connection, tenantId, memberId, true);
            if (row == null) {
                throw new DirectoryException(ErrorCode.MEMBER_NOT_FOUND, "member not found in tenant");
            }
            List<AssignmentRow> rows = loadAssignments(connection, tenantId, memberId);
            Membership.Member updated;
            try {
                updated = Membership.dismiss(toMember(row, rows), at);
            } catch (Membership.RuleException rule) {
                throw mapRule(rule);
            }
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("assignment") + " SET valid_until = ? WHERE tenant_id = ? AND member_id = ? "
                            + "AND valid_from < ? AND (valid_until IS NULL OR valid_until > ?)")) {
                update.setTimestamp(1, Timestamp.from(at));
                update.setString(2, tenantId);
                update.setString(3, memberId);
                update.setTimestamp(4, Timestamp.from(at));
                update.setTimestamp(5, Timestamp.from(at));
                update.executeUpdate();
            }
            try (PreparedStatement delete = connection.prepareStatement(
                    "DELETE FROM " + table("assignment") + " WHERE tenant_id = ? AND member_id = ? AND valid_from >= ?")) {
                delete.setString(1, tenantId);
                delete.setString(2, memberId);
                delete.setTimestamp(3, Timestamp.from(at));
                delete.executeUpdate();
            }
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("member") + " SET status = 'DISABLED', lifecycle_ver = ?, updated_at = ? "
                            + "WHERE tenant_id = ? AND member_id = ?")) {
                update.setLong(1, updated.lifecycleVer());
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, tenantId);
                update.setString(4, memberId);
                update.executeUpdate();
            }
            bumpRevision(connection, tenantId, now);
            return memberView(updated, row.displayName);
        });
    }

    // ---------- 只读查询与预检 ----------

    /** 按指定时间查询成员的有效任职（from <= at < until）。 */
    public List<AssignmentView> assignmentsAt(String tenantId, String memberId, Instant at) {
        if (at == null) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "at required");
        }
        return tx(connection -> {
            if (memberRow(connection, tenantId, memberId, false) == null) {
                throw new DirectoryException(ErrorCode.MEMBER_NOT_FOUND, "member not found in tenant");
            }
            List<AssignmentView> result = new ArrayList<>();
            for (AssignmentRow row : loadAssignments(connection, tenantId, memberId)) {
                if (!at.isBefore(row.from) && (row.until == null || at.isBefore(row.until))) {
                    result.add(new AssignmentView(row.assignmentId, tenantId, memberId, row.orgId, row.kind, row.from,
                            row.until));
                }
            }
            return result;
        });
    }

    public List<OrgView> listOrgs(String tenantId) {
        return tx(connection -> {
            List<OrgView> result = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT org_id, tenant_id, parent_id, name, version FROM " + table("org_unit")
                            + " WHERE tenant_id = ? ORDER BY org_id")) {
                query.setString(1, tenantId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        result.add(new OrgView(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                                rs.getLong(5)));
                    }
                }
            }
            return result;
        });
    }

    public List<MemberView> listMembers(String tenantId) {
        return tx(connection -> {
            List<MemberView> result = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT member_id, tenant_id, pool_id, principal_id, display_name, status, lifecycle_ver FROM "
                            + table("member") + " WHERE tenant_id = ? ORDER BY member_id")) {
                query.setString(1, tenantId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        result.add(new MemberView(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                                rs.getString(5), rs.getString(6), rs.getLong(7)));
                    }
                }
            }
            return result;
        });
    }

    public MemberView getMember(String tenantId, String memberId) {
        return tx(connection -> {
            MemberRow row = memberRow(connection, tenantId, memberId, false);
            if (row == null) {
                throw new DirectoryException(ErrorCode.MEMBER_NOT_FOUND, "member not found in tenant");
            }
            return new MemberView(row.memberId, row.tenantId, row.poolId, row.principalId, row.displayName, row.status,
                    row.lifecycleVer);
        });
    }

    public TenantView getTenant(String tenantId) {
        return tx(connection -> {
            TenantRow row = selectTenant(connection, tenantId);
            if (row == null) {
                throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant not found");
            }
            return viewOf(row);
        });
    }

    public List<TenantView> listTenants() {
        return tx(connection -> {
            List<TenantView> result = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT * FROM " + table("tenant") + " ORDER BY tenant_id");
                 ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    result.add(viewOf(mapTenant(rs)));
                }
            }
            return result;
        });
    }

    /** 导出/迁移/清理预检（API-080 等价）：只读，不自动清理任何客户数据。 */
    public PreflightResult preflight(String tenantId, String action, Instant now) {
        if (action == null || !Set.of("EXPORT", "MOVE", "CLEAN").contains(action)) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "unsupported preflight action");
        }
        return tx(connection -> {
            TenantRow row = selectTenant(connection, tenantId);
            if (row == null) {
                throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant not found");
            }
            List<String> blockers = new ArrayList<>();
            switch (action) {
                case "EXPORT" -> {
                }
                case "MOVE" -> {
                    if (row.status != TenantLifecycle.Status.ACTIVE) {
                        blockers.add("TENANT_NOT_ACTIVE");
                    }
                }
                case "CLEAN" -> {
                    blockers.add("RETENTION_ACTIVE");
                    blockers.add("NO_AUTO_CLEAN");
                }
                default -> throw new DirectoryException(ErrorCode.INVALID_INPUT, "unsupported preflight action");
            }
            String planRef = "plan_" + sha256Hex(tenantId + "|" + action + "|" + row.status.name() + "|"
                    + row.version).substring(0, 12);
            return new PreflightResult(planRef, List.copyOf(blockers));
        });
    }

    public List<String> notifications(String tenantId) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT event_type || '|' || request_key || '|' || payload FROM " + table("tenant_notification")
                            + " WHERE tenant_id = ? ORDER BY id")) {
                query.setString(1, tenantId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        rows.add(rs.getString(1));
                    }
                }
            }
            return rows;
        });
    }

    public int countRows(String tableName, String tenantId) {
        if (!TABLES.contains(tableName)) {
            throw new DirectoryException(ErrorCode.INVALID_INPUT, "unknown table");
        }
        return tx(connection -> count(connection, tableName, tenantId));
    }

    // ---------- 内部实现 ----------

    private static final class TenantRow {
        String tenantId;
        String name;
        TenantLifecycle.Status status;
        long version;
        String step;
        TenantLifecycle.Quota quota;
        Instant expiresAt;
        String adminSubject;
        Instant createdAt;
        Instant updatedAt;
    }

    private record RequestRow(String requestKey, String tenantId, String action, String status, String step,
                              long version) {
    }

    private record OrgRow(String orgId, String tenantId, String parentId, String name, long version) {
    }

    private static final class MemberRow {
        String memberId;
        String tenantId;
        String poolId;
        String principalId;
        String displayName;
        String status;
        long lifecycleVer;
    }

    private static final class AssignmentRow {
        String assignmentId;
        String memberId;
        String orgId;
        String kind;
        Instant from;
        Instant until;
    }

    @FunctionalInterface
    private interface Work<T> {
        T apply(Connection connection) throws SQLException;
    }

    private void requirePlatform(Caller caller) {
        if (caller == null || !caller.platform() || caller.actions() == null
                || !caller.actions().contains("tenant:manage")) {
            throw new DirectoryException(ErrorCode.UNAUTHORIZED, "tenant:manage platform action required");
        }
    }

    private void requireTenantAdmin(Caller caller, String tenantId) {
        if (caller == null || caller.platform() || caller.actions() == null
                || !caller.actions().contains("directory:manage") || tenantId == null
                || !tenantId.equals(caller.tenantId())) {
            throw new DirectoryException(ErrorCode.UNAUTHORIZED, "directory:manage for own tenant required");
        }
    }

    private DirectoryException mapRule(Membership.RuleException rule) {
        ErrorCode code = switch (rule.code()) {
            case INVALID -> ErrorCode.INVALID_INPUT;
            case PRIMARY_OVERLAP -> ErrorCode.PRIMARY_OVERLAP;
            case MEMBER_DISABLED -> ErrorCode.MEMBER_DISABLED;
            case NOT_FOUND -> ErrorCode.ORG_NOT_FOUND;
            case CROSS_TENANT -> ErrorCode.CROSS_TENANT;
            case CYCLE -> ErrorCode.CYCLE;
            case VERSION_CONFLICT -> ErrorCode.VERSION_CONFLICT;
            case INVALID_TRANSITION -> ErrorCode.INVALID_TRANSITION;
            case QUOTA_EXCEEDED -> ErrorCode.QUOTA_EXCEEDED;
            case FORGED_MEMBER -> ErrorCode.FORGED_MEMBER;
            case ASSIGNMENT_EXPIRED -> ErrorCode.ASSIGNMENT_EXPIRED;
        };
        return new DirectoryException(code, rule.getMessage());
    }

    private static String safeCode(String detail) {
        return detail != null && detail.matches("^[A-Z0-9_-]{1,64}$") ? detail : "UNSPECIFIED";
    }

    private TenantRow lockOperationalTenant(Connection connection, String tenantId, long expectedVersion)
            throws SQLException {
        TenantRow tenant = lockTenant(connection, tenantId);
        if (tenant == null) {
            throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant not found");
        }
        String block = TenantLifecycle.blockReason(tenant.status);
        if (block != null) {
            throw new DirectoryException(ErrorCode.TENANT_NOT_ACTIVE, block);
        }
        long revision = lockRevision(connection, tenantId);
        if (revision != expectedVersion) {
            throw new DirectoryException(ErrorCode.VERSION_CONFLICT, "directory version conflict");
        }
        return tenant;
    }

    private TenantRow lockTenant(Connection connection, String tenantId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("tenant") + " WHERE tenant_id = ? FOR UPDATE")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? mapTenant(rs) : null;
            }
        }
    }

    private TenantRow selectTenant(Connection connection, String tenantId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("tenant") + " WHERE tenant_id = ?")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? mapTenant(rs) : null;
            }
        }
    }

    private TenantRow mapTenant(ResultSet rs) throws SQLException {
        TenantRow row = new TenantRow();
        row.tenantId = rs.getString("tenant_id");
        row.name = rs.getString("name");
        row.status = TenantLifecycle.Status.valueOf(rs.getString("status"));
        row.version = rs.getLong("version");
        row.step = rs.getString("step");
        row.quota = new TenantLifecycle.Quota(rs.getInt("quota_members"), rs.getInt("quota_orgs"),
                rs.getInt("quota_assignments"));
        Timestamp expires = rs.getTimestamp("expires_at");
        row.expiresAt = expires == null ? null : expires.toInstant();
        row.adminSubject = rs.getString("admin_subject");
        row.createdAt = rs.getTimestamp("created_at").toInstant();
        row.updatedAt = rs.getTimestamp("updated_at").toInstant();
        return row;
    }

    private TenantView viewOf(TenantRow row) {
        return new TenantView(row.tenantId, row.name, row.status.name(), row.version, row.step, row.quota,
                row.expiresAt, row.adminSubject, row.createdAt, row.updatedAt);
    }

    private TenantChangeResult receipt(TenantRow row, String requestKey) {
        return new TenantChangeResult(row.tenantId, row.status.name(), row.version, row.step, requestKey);
    }

    private RequestRow selectRequest(Connection connection, String requestKey) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT request_key, tenant_id, action, status, step, version FROM " + table("tenant_request")
                        + " WHERE request_key = ?")) {
            query.setString(1, requestKey);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? new RequestRow(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                        rs.getString(5), rs.getLong(6)) : null;
            }
        }
    }

    private void insertRequest(Connection connection, String requestKey, String tenantId, String action, String status,
                               String step, long version, Instant now) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("tenant_request") + " (request_key, tenant_id, action, status, step, version, "
                        + "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, requestKey);
            insert.setString(2, tenantId);
            insert.setString(3, action);
            insert.setString(4, status);
            insert.setString(5, step);
            insert.setLong(6, version);
            insert.setTimestamp(7, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private boolean stepDone(Connection connection, String tenantId, String step) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT 1 FROM " + table("tenant_provision_step") + " WHERE tenant_id = ? AND step_name = ?")) {
            query.setString(1, tenantId);
            query.setString(2, step);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next();
            }
        }
    }

    private void markStep(Connection connection, String tenantId, String step, String requestKey, Instant now)
            throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("tenant_provision_step") + " (tenant_id, step_name, request_key, done_at) "
                        + "VALUES (?, ?, ?, ?)")) {
            insert.setString(1, tenantId);
            insert.setString(2, step);
            insert.setString(3, requestKey);
            insert.setTimestamp(4, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private void notifyModule(Connection connection, String tenantId, String eventType, String requestKey,
                              String payload, Instant now) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("tenant_notification") + " (tenant_id, event_type, request_key, payload, "
                        + "created_at) VALUES (?, ?, ?, ?, ?)")) {
            insert.setString(1, tenantId);
            insert.setString(2, eventType);
            insert.setString(3, requestKey);
            insert.setString(4, payload == null ? "" : payload);
            insert.setTimestamp(5, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private long lockRevision(Connection connection, String tenantId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT version FROM " + table("directory_revision") + " WHERE tenant_id = ? FOR UPDATE")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    throw new DirectoryException(ErrorCode.TENANT_NOT_FOUND, "tenant revision missing");
                }
                return rs.getLong(1);
            }
        }
    }

    private void bumpRevision(Connection connection, String tenantId, Instant now) throws SQLException {
        try (PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table("directory_revision") + " SET version = version + 1 WHERE tenant_id = ?")) {
            update.setString(1, tenantId);
            update.executeUpdate();
        }
        try (PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table("tenant") + " SET updated_at = ? WHERE tenant_id = ?")) {
            update.setTimestamp(1, Timestamp.from(now));
            update.setString(2, tenantId);
            update.executeUpdate();
        }
    }

    private int count(Connection connection, String tableName, String tenantId) throws SQLException {
        String column = "tenant".equals(tableName) ? "tenant_id" : "tenant_id";
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT count(*) FROM " + table(tableName) + " WHERE " + column + " = ?")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        }
    }

    private OrgRow orgRow(Connection connection, String tenantId, String orgId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT org_id, tenant_id, parent_id, name, version FROM " + table("org_unit")
                        + " WHERE tenant_id = ? AND org_id = ?")) {
            query.setString(1, tenantId);
            query.setString(2, orgId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? new OrgRow(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                        rs.getLong(5)) : null;
            }
        }
    }

    private boolean orgExistsInOtherTenant(Connection connection, String tenantId, String orgId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT 1 FROM " + table("org_unit") + " WHERE org_id = ? AND tenant_id <> ? LIMIT 1")) {
            query.setString(1, orgId);
            query.setString(2, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next();
            }
        }
    }

    private void requireOrgInTenant(Connection connection, String tenantId, String orgId) throws SQLException {
        if (orgRow(connection, tenantId, orgId) != null) {
            return;
        }
        if (orgExistsInOtherTenant(connection, tenantId, orgId)) {
            throw new DirectoryException(ErrorCode.CROSS_TENANT, "org belongs to another tenant");
        }
        throw new DirectoryException(ErrorCode.ORG_NOT_FOUND, "org not found");
    }

    private boolean orgNameExists(Connection connection, String tenantId, String parentId, String name)
            throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT 1 FROM " + table("org_unit") + " WHERE tenant_id = ? AND parent_id = ? AND name = ?")) {
            query.setString(1, tenantId);
            query.setString(2, parentId);
            query.setString(3, name);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next();
            }
        }
    }

    private Map<String, OrganizationTree.Node> loadTree(Connection connection, String tenantId) throws SQLException {
        Map<String, OrganizationTree.Node> nodes = new LinkedHashMap<>();
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT org_id, tenant_id, parent_id, name, version FROM " + table("org_unit")
                        + " WHERE tenant_id = ? ORDER BY org_id")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    OrganizationTree.Node node = new OrganizationTree.Node(rs.getString(1), rs.getString(2),
                            rs.getString(3), rs.getString(4), rs.getLong(5));
                    nodes.put(node.orgId(), node);
                }
            }
        }
        return nodes;
    }

    private Map<String, OrganizationTree.Node> lockTree(Connection connection, String tenantId) throws SQLException {
        Map<String, OrganizationTree.Node> nodes = new LinkedHashMap<>();
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT org_id, tenant_id, parent_id, name, version FROM " + table("org_unit")
                        + " WHERE tenant_id = ? ORDER BY org_id FOR UPDATE")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    OrganizationTree.Node node = new OrganizationTree.Node(rs.getString(1), rs.getString(2),
                            rs.getString(3), rs.getString(4), rs.getLong(5));
                    nodes.put(node.orgId(), node);
                }
            }
        }
        return nodes;
    }

    private MemberRow memberRow(Connection connection, String tenantId, String memberId, boolean lock)
            throws SQLException {
        String sql = "SELECT * FROM " + table("member") + " WHERE tenant_id = ? AND member_id = ?"
                + (lock ? " FOR UPDATE" : "");
        try (PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, tenantId);
            query.setString(2, memberId);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                MemberRow row = new MemberRow();
                row.memberId = rs.getString("member_id");
                row.tenantId = rs.getString("tenant_id");
                row.poolId = rs.getString("pool_id");
                row.principalId = rs.getString("principal_id");
                row.displayName = rs.getString("display_name");
                row.status = rs.getString("status");
                row.lifecycleVer = rs.getLong("lifecycle_ver");
                return row;
            }
        }
    }

    private List<AssignmentRow> loadAssignments(Connection connection, String tenantId, String memberId)
            throws SQLException {
        List<AssignmentRow> rows = new ArrayList<>();
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("assignment") + " WHERE tenant_id = ? AND member_id = ? "
                        + "ORDER BY valid_from, kind DESC, assignment_id")) {
            query.setString(1, tenantId);
            query.setString(2, memberId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    AssignmentRow row = new AssignmentRow();
                    row.assignmentId = rs.getString("assignment_id");
                    row.memberId = rs.getString("member_id");
                    row.orgId = rs.getString("org_id");
                    row.kind = rs.getString("kind");
                    row.from = rs.getTimestamp("valid_from").toInstant();
                    Timestamp until = rs.getTimestamp("valid_until");
                    row.until = until == null ? null : until.toInstant();
                    rows.add(row);
                }
            }
        }
        return rows;
    }

    private Membership.Member toMember(MemberRow row, List<AssignmentRow> assignments) {
        List<Membership.AssignmentInterval> intervals = new ArrayList<>();
        for (AssignmentRow assignment : assignments) {
            intervals.add(new Membership.AssignmentInterval(assignment.orgId,
                    Membership.AssignmentKind.valueOf(assignment.kind), assignment.from, assignment.until));
        }
        return new Membership.Member(row.memberId, row.tenantId,
                new Membership.SubjectRef(row.poolId, row.principalId), row.status, row.lifecycleVer, intervals);
    }

    private MemberView memberView(Membership.Member member, String displayName) {
        return new MemberView(member.memberId(), member.tenantId(), member.subject().poolId(),
                member.subject().principalId(), displayName, member.status(), member.lifecycleVer());
    }

    private String table(String name) {
        return "\"" + schema + "\"." + name;
    }

    private Connection open() throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(jdbcUrl, props);
    }

    private <T> T tx(Work<T> work) {
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            T result = work.apply(connection);
            connection.commit();
            return result;
        } catch (DirectoryException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("directory tx failed", error);
        } finally {
            closeQuietly(connection);
        }
    }

    private static String shortId() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 12);
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException("sha256 unavailable", error);
        }
    }

    private static void rollbackQuietly(Connection connection) {
        if (connection != null) {
            try {
                connection.rollback();
            } catch (SQLException ignored) {
                // 回滚失败不掩盖主异常
            }
        }
    }

    private static void closeQuietly(Connection connection) {
        if (connection != null) {
            try {
                connection.close();
            } catch (SQLException ignored) {
                // 关闭失败不影响结果
            }
        }
    }
}
