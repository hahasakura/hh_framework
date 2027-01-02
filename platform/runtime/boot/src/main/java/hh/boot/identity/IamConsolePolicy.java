package hh.boot.identity;

import hh.policy.domain.DecisionService;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/**
 * 管理台授权决策（P07 DecisionService 装配）：策略持久化在 iam_policy.policy_row，
 * 启动时加载（空库时种子内置 admin 策略），管理台新增/启停策略后整体重载决策引擎；
 * 存储不可用时退回内置管理员策略内存兜底（不产生持久化写入）。
 */
@Component
public class IamConsolePolicy {
    private static final Logger log = LoggerFactory.getLogger(IamConsolePolicy.class);
    public static final String RESOURCE = "hh-iam-console";
    public static final String ACCESS = "console.access";
    public static final String DIRECTORY_MANAGE = "directory:manage";
    public static final String CATALOG_MANAGE = "catalog:manage";
    public static final String CREDENTIAL_MANAGE = "credential:manage";
    public static final String POLICY_MANAGE = "policy:manage";
    public static final String MFA_MANAGE = "mfa:manage";
    public static final String MACHINE_MANAGE = "machine:manage";
    public static final String GRANT_MANAGE = "grant:manage";
    public static final List<String> ACTIONS = List.of(ACCESS, DIRECTORY_MANAGE, CATALOG_MANAGE, CREDENTIAL_MANAGE,
            POLICY_MANAGE, MFA_MANAGE, MACHINE_MANAGE, GRANT_MANAGE);
    public static final String ADMIN_SUBJECT = "default/admin";
    private static final String ADMIN_POLICY_PREFIX = "pol-admin-";

    private final IamPolicyStore store;
    private volatile DecisionService decisions = new DecisionService();

    public IamConsolePolicy(IamPolicyStore store) {
        this.store = store;
        if (!store.available()) {
            DecisionService fallback = new DecisionService();
            for (DecisionService.PolicyRow row : adminSeedRows()) {
                fallback.addPolicy(row);
            }
            decisions = fallback;
            log.warn("IAM 授权策略存储不可用，使用内置管理员策略内存兜底");
            return;
        }
        seedAdminIfMissing();
        reload();
        log.info("IAM 授权策略装配就绪：{} 条（iam_policy.policy_row）", list().size());
    }

    private static List<DecisionService.PolicyRow> adminSeedRows() {
        Instant now = Instant.now();
        List<DecisionService.PolicyRow> rows = new ArrayList<>();
        for (String action : ACTIONS) {
            rows.add(new DecisionService.PolicyRow(ADMIN_POLICY_PREFIX + action.replace(':', '-'), "MEMBER",
                    ADMIN_SUBJECT, RESOURCE, action, DecisionService.ScopeKind.TENANT_ALL, List.of(), Set.of(), Set.of(),
                    now.minus(Duration.ofHours(1)), now.plus(Duration.ofDays(3650)), 1, true));
        }
        return rows;
    }

    private void seedAdminIfMissing() {
        Set<String> existing = new LinkedHashSet<>();
        for (DecisionService.PolicyRow row : store.loadAll()) {
            existing.add(row.policyId());
        }
        for (DecisionService.PolicyRow row : adminSeedRows()) {
            if (!existing.contains(row.policyId())) {
                store.save(row);
            }
        }
    }

    /** 从持久化存储整体重载决策引擎（策略变更后调用）。 */
    private synchronized void reload() {
        DecisionService fresh = new DecisionService();
        for (DecisionService.PolicyRow row : store.loadAll()) {
            fresh.addPolicy(row);
        }
        decisions = fresh;
    }

    public List<DecisionService.PolicyRow> list() {
        if (!store.available()) {
            return adminSeedRows();
        }
        return store.loadAll();
    }

    public boolean isBuiltinAdminPolicy(String policyId) {
        return policyId != null && policyId.startsWith(ADMIN_POLICY_PREFIX);
    }

    /** 为成员新增一条管理台动作策略（TENANT_ALL，默认有效期约 10 年）；同一主体同动作不允许重复。 */
    public synchronized DecisionService.PolicyRow addMemberPolicy(String subjectId, String actionId) {
        if (!store.available()) {
            throw new IllegalStateException("策略存储不可用");
        }
        String subject = subjectId == null ? "" : subjectId.trim();
        String action = actionId == null ? "" : actionId.trim();
        if (!subject.matches("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.@-]+$")) {
            throw new IllegalArgumentException("主体格式应为 pool/principal，例如 default/zhangsan");
        }
        if (!ACTIONS.contains(action)) {
            throw new IllegalArgumentException("不支持的动作：" + action);
        }
        for (DecisionService.PolicyRow row : store.loadAll()) {
            if ("MEMBER".equals(row.subjectKind()) && row.subjectId().equals(subject)
                    && RESOURCE.equals(row.resourceId()) && action.equals(row.actionId())) {
                throw new IllegalArgumentException("该主体已存在同动作策略：" + row.policyId());
            }
        }
        Instant now = Instant.now();
        DecisionService.PolicyRow row = new DecisionService.PolicyRow(
                "pol-" + UUID.randomUUID().toString().replace("-", "").substring(0, 12), "MEMBER", subject, RESOURCE,
                action, DecisionService.ScopeKind.TENANT_ALL, List.of(), Set.of(), Set.of(), now.minusSeconds(30),
                now.plus(Duration.ofDays(3650)), 1, true);
        store.save(row);
        reload();
        return row;
    }

    /** 启用/停用策略；内置管理员策略禁止停用，避免管理台被锁死。 */
    public synchronized void toggle(String policyId, boolean enable) {
        if (!store.available()) {
            throw new IllegalStateException("策略存储不可用");
        }
        String id = policyId == null ? "" : policyId.trim();
        if (store.find(id).isEmpty()) {
            throw new IllegalArgumentException("策略不存在：" + id);
        }
        if (isBuiltinAdminPolicy(id) && !enable) {
            throw new IllegalArgumentException("内置管理员策略不允许停用");
        }
        if (!store.toggle(id, enable)) {
            throw new IllegalArgumentException("策略不存在：" + id);
        }
        reload();
    }

    /** 对管理台动作做授权决策；subject 形如 default/admin。 */
    public DecisionService.Decision check(String subject, String action, String orgId) {
        DecisionService current = decisions;
        DecisionService.RequestContext context = current.context("console-" + UUID.randomUUID());
        DecisionService.Facts facts = new DecisionService.Facts(subject, null, orgId, Set.of(), Set.of(),
                RESOURCE, action, Instant.now(), context, null);
        return current.authorize(facts);
    }
}
