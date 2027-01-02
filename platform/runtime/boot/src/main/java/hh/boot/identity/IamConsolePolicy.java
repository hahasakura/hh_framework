package hh.boot.identity;

import hh.policy.domain.DecisionService;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.springframework.stereotype.Component;

/**
 * 管理台授权决策（P07 DecisionService 装配切片）：为管理台动作建立内存策略种子——
 * 仅主体 default/admin 在 TENANT_ALL 范围内允许访问管理台并执行 directory:manage / catalog:manage / credential:manage，
 * 其他主体无匹配策略一律拒绝（NO_POLICY）。
 * 说明：策略目前为启动种子（尚未持久化），后续由 P05 授权工作台与持久化策略存储替换。
 */
@Component
public class IamConsolePolicy {
    public static final String RESOURCE = "hh-iam-console";
    public static final String ACCESS = "console.access";
    public static final String DIRECTORY_MANAGE = "directory:manage";
    public static final String CATALOG_MANAGE = "catalog:manage";
    public static final String CREDENTIAL_MANAGE = "credential:manage";
    private static final String ADMIN_SUBJECT = "default/admin";
    private final DecisionService decisions = new DecisionService();

    public IamConsolePolicy() {
        Instant now = Instant.now();
        for (String action : List.of(ACCESS, DIRECTORY_MANAGE, CATALOG_MANAGE, CREDENTIAL_MANAGE)) {
            decisions.addPolicy(new DecisionService.PolicyRow(
                    "pol-admin-" + action.replace(':', '-'), "MEMBER", ADMIN_SUBJECT, RESOURCE, action,
                    DecisionService.ScopeKind.TENANT_ALL, List.of(), Set.of(), Set.of(),
                    now.minus(Duration.ofHours(1)), now.plus(Duration.ofDays(3650)), 1, true));
        }
    }

    /** 对管理台动作做授权决策；subject 形如 default/admin。 */
    public DecisionService.Decision check(String subject, String action, String orgId) {
        DecisionService.RequestContext context = decisions.context("console-" + UUID.randomUUID());
        DecisionService.Facts facts = new DecisionService.Facts(subject, null, orgId, Set.of(), Set.of(),
                RESOURCE, action, Instant.now(), context, null);
        return decisions.authorize(facts);
    }
}
