package hh.gateway.domain;

import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * R02 开放网关与调用方授权：机器调用仅能在授权产品与 scope 内读取，可识别测试配额并按策略窗口恢复；
 * 机器调用不触发交互登录或 PKCE，公共客户端不能取得机器授权；代表用户的操作缺有效委托直接拒绝、不回退服务身份；
 * 未开通产品、撤权、超范围、绕过网关直连、外部调用内部动作、用户/机器凭证混用、旧撤销版本与伪造转发头均拒绝。
 */
public final class CallerGrant {
    public enum ActorType { MACHINE, PUBLIC_CLIENT, USER }
    public enum Visibility { EXTERNAL, INTERNAL }

    public record Grant(String callerId, ActorType actorType, Set<String> products,
                        Map<String, Set<String>> scopesByProduct, String revocationVersion, boolean active) {
    }

    public record Delegation(String token, String callerId, String userId, String product, Set<String> scopes,
                             Instant expiresAt, boolean active) {
    }

    public record QuotaPolicy(int limit, Instant windowStart, Duration window, boolean recoverable) {
    }

    public record AccessRequest(String callerId, ActorType actorType, String product, String scope,
                                Visibility visibility, boolean externalEntry, boolean viaGateway,
                                String delegationToken, String revocationVersion, Set<String> credentialTypes,
                                Map<String, String> headers, String action, QuotaPolicy quotaPolicy, int quotaUsed,
                                Instant now) {
    }

    public record Decision(boolean allowed, String reason, boolean recoverable, boolean requiresInteractiveLogin,
                           boolean pkceRequired, Instant retryAt) {
    }

    private final Map<String, Grant> grants = new LinkedHashMap<>();
    private final Map<String, Delegation> delegations = new LinkedHashMap<>();

    public synchronized void registerGrant(Grant grant) {
        grants.put(grant.callerId(), grant);
    }

    public synchronized void revoke(String callerId, String newRevocationVersion) {
        Grant g = grants.get(callerId);
        if (g == null) throw new IllegalArgumentException("CALLER_NOT_FOUND");
        grants.put(callerId, new Grant(g.callerId(), g.actorType(), g.products(), g.scopesByProduct(), newRevocationVersion, false));
    }

    public synchronized void registerDelegation(Delegation d) {
        delegations.put(d.token(), d);
    }

    public synchronized Decision authorize(AccessRequest r) {
        if (r == null || r.now() == null || blank(r.callerId())) throw new IllegalArgumentException("INVALID_INPUT");
        Set<String> creds = r.credentialTypes() == null ? Set.of() : r.credentialTypes();
        // 用户与机器凭证混用拒绝
        if (creds.contains("user") && creds.contains("machine")) {
            return deny("CREDENTIAL_MIXING_FORBIDDEN");
        }
        // 非网关链路携带伪造转发头拒绝
        if (!r.viaGateway() && hasForgedForwardHeader(r.headers())) {
            return deny("FORGED_FORWARD_HEADER");
        }
        // 内部动作不得从外部入口调用
        if (r.visibility() == Visibility.INTERNAL && r.externalEntry()) {
            return deny("INTERNAL_ACTION_FORBIDDEN");
        }
        // 公共客户端不能取得机器授权
        if (r.actorType() == ActorType.PUBLIC_CLIENT && ("machine".equalsIgnoreCase(r.action()) || creds.contains("machine"))) {
            return deny("PUBLIC_CLIENT_MACHINE_FORBIDDEN");
        }
        // 越过网关直接调用无法读取数据
        if (!r.viaGateway() && (r.actorType() == ActorType.MACHINE || "machine".equalsIgnoreCase(r.action()))) {
            return deny("GATEWAY_REQUIRED");
        }
        Grant g = grants.get(r.callerId());
        if (g == null) return deny("CALLER_NOT_FOUND");
        if (!g.active()) return deny("CALLER_REVOKED");
        if (r.revocationVersion() != null && !Objects.equals(r.revocationVersion(), g.revocationVersion())) {
            return deny("STALE_REVOCATION_VERSION");
        }
        if (!g.products().contains(r.product())) {
            return deny("PRODUCT_NOT_SUBSCRIBED");
        }
        Set<String> allowedScopes = g.scopesByProduct().getOrDefault(r.product(), Set.of());
        if (!allowedScopes.contains(r.scope())) {
            return deny("OUT_OF_SCOPE");
        }
        // 代表用户的操作必须有有效委托，不能回退到服务/机器身份
        if ("user".equalsIgnoreCase(r.action())) {
            Delegation d = r.delegationToken() == null ? null : delegations.get(r.delegationToken());
            if (d == null || !d.active() || !Objects.equals(d.callerId(), r.callerId())
                    || !Objects.equals(d.product(), r.product()) || !d.scopes().contains(r.scope())
                    || !r.now().isBefore(d.expiresAt())) {
                return deny("DELEGATION_REQUIRED");
            }
        }
        // 测试配额：未到恢复时间且超限时识别并可恢复，到窗口结束自动恢复
        if (r.quotaPolicy() != null) {
            QuotaPolicy q = r.quotaPolicy();
            if (r.quotaUsed() >= q.limit()) {
                Instant retryAt = q.windowStart().plus(q.window());
                if (q.recoverable() && !r.now().isBefore(retryAt)) {
                    return new Decision(true, "QUOTA_RECOVERED", false, false, false, null);
                }
                return new Decision(false, "QUOTA_EXCEEDED", q.recoverable(), false, false, retryAt);
            }
        }
        // 机器调用不触发交互登录或 PKCE
        return new Decision(true, "ALLOWED", false, false, false, null);
    }

    private static Decision deny(String reason) {
        return new Decision(false, reason, false, false, false, null);
    }

    private static boolean hasForgedForwardHeader(Map<String, String> headers) {
        if (headers == null) return false;
        for (String key : headers.keySet()) {
            if (key == null) continue;
            String k = key.toLowerCase(Locale.ROOT);
            if (k.contains("x-forwarded-user") || k.startsWith("x-gateway-") || k.startsWith("x-internal-")) return true;
        }
        return false;
    }

    private static boolean blank(String v) { return v == null || v.isBlank(); }
}
