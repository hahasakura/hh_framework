package hh.gateway.interfaces;

import hh.gateway.interfaces.RequestGuard.ContextView;
import hh.gateway.interfaces.RequestGuard.GuardException;
import hh.gateway.interfaces.RequestGuard.IdentityClass;
import hh.gateway.interfaces.RequestGuard.ResultView;
import hh.gateway.interfaces.RequestGuard.SubmitResult;
import hh.gateway.interfaces.RequestGuard.TrustedContext;
import hh.gateway.state.GatewayAuthority;
import hh.gateway.state.GatewayStateStore;
import hh.gateway.state.GatewayStateStore.ContextData;
import hh.gateway.state.GatewayStateStore.StateUnavailable;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.function.Supplier;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * P06 网关多用户池/多签发方路由守卫（R10）：按访问令牌未验证载荷中的 iss 选择对应池的独立
 * {@link RequestGuard} 配置（issuer/audience/权威端口），再由该守卫完成完整签名、受众、撤销、
 * 池声明与上下文校验，避免跨池/跨签发方混用。签名验证失败时绝不因路由选择而降级或跳过校验。
 * 所有池共享同一 {@link GatewayStateStore}（PostgreSQL），不同池上下文仍按池/主体隔离拒绝复用。
 */
public final class MultiPoolRequestGuard {
    private static final Pattern ISS = Pattern.compile("\"iss\"\\s*:\\s*\"([^\"]+)\"");

    /** 单池运行端点：池标识、精确签发方、资源受众与领域权威端口。 */
    public record PoolEndpoint(String poolId, String issuer, String resourceAudience, GatewayAuthority authority) {
    }

    private record Route(PoolEndpoint endpoint, RequestGuard guard) {
    }

    private final Map<String, Route> byIssuer = new LinkedHashMap<>();
    private final Map<String, Route> byPool = new LinkedHashMap<>();
    private final GatewayStateStore store;
    private final ThreadLocal<TrustedContext> requestContext = new ThreadLocal<>();

    public MultiPoolRequestGuard(Map<String, PoolEndpoint> endpoints, GatewayStateStore store, Duration maxStaleness) {
        if (endpoints == null || endpoints.isEmpty() || store == null) {
            throw new GuardException("INVALID_INPUT");
        }
        this.store = store;
        for (Map.Entry<String, PoolEndpoint> item : endpoints.entrySet()) {
            PoolEndpoint endpoint = item.getValue();
            if (endpoint == null || endpoint.poolId() == null || endpoint.poolId().isBlank()
                    || endpoint.issuer() == null || endpoint.issuer().isBlank()
                    || endpoint.resourceAudience() == null || endpoint.resourceAudience().isBlank()
                    || endpoint.authority() == null) {
                throw new GuardException("INVALID_INPUT");
            }
            if (!endpoint.poolId().equals(item.getKey())) {
                throw new GuardException("INVALID_INPUT");
            }
            if (byPool.containsKey(endpoint.poolId()) || byIssuer.containsKey(endpoint.issuer())) {
                throw new GuardException("INVALID_INPUT");
            }
            RequestGuard guard = new RequestGuard(endpoint.issuer(), endpoint.resourceAudience(), endpoint.authority(),
                    store, maxStaleness == null ? Duration.ofSeconds(5) : maxStaleness);
            Route route = new Route(endpoint, guard);
            byPool.put(endpoint.poolId(), route);
            byIssuer.put(endpoint.issuer(), route);
        }
    }

    /** 按未验证 iss 选择池端点；格式非法或未知签发方立即拒绝（随后仍由守卫完整验签）。 */
    private Route route(String token) {
        if (token == null || token.isBlank()) {
            throw new GuardException("TOKEN_MALFORMED");
        }
        String[] parts = token.split("\\.");
        if (parts.length != 3) {
            throw new GuardException("TOKEN_MALFORMED");
        }
        String payload;
        try {
            payload = new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8);
        } catch (RuntimeException failure) {
            throw new GuardException("TOKEN_MALFORMED");
        }
        Matcher matcher = ISS.matcher(payload);
        if (!matcher.find()) {
            throw new GuardException("ISSUER_MISMATCH");
        }
        Route route = byIssuer.get(matcher.group(1));
        if (route == null) {
            throw new GuardException("UNKNOWN_ISSUER");
        }
        return route;
    }

    private Route routeByPool(String poolId) {
        Route route = poolId == null ? null : byPool.get(poolId);
        if (route == null) {
            throw new GuardException("CONTEXT_STALE");
        }
        return route;
    }

    private static RequestGuard.Claims verified(Route route, RequestGuard.Claims claims) {
        if (claims == null || !route.endpoint().poolId().equals(claims.poolId())) {
            throw new GuardException("POOL_MISMATCH");
        }
        return claims;
    }

    public RequestGuard.Claims verifyAccessToken(String token, Instant now, String requiredScope, String expectedClientId) {
        Route route = route(token);
        return verified(route, route.guard().verifyAccessToken(token, now, requiredScope, expectedClientId));
    }

    public TrustedContext enter(String token, String path, IdentityClass identity, Map<String, String> headers,
                                boolean exactMember, Instant now, String requiredScope, String expectedClientId) {
        Route route = route(token);
        route.guard().verifyAccessToken(token, now, requiredScope, expectedClientId);
        return route.guard().enter(token, path, identity, headers, exactMember, now, requiredScope, expectedClientId);
    }

    public ContextView createContext(String token, String entryId, String tenantId, String memberId, String orgId,
                                     String tabId, Instant now, Duration ttl) {
        Route route = route(token);
        route.guard().verifyAccessToken(token, now, "openid", null);
        return route.guard().createContext(token, entryId, tenantId, memberId, orgId, tabId, now, ttl);
    }

    public ContextView switchTenant(String token, String currentContextRef, String newEntryId, String newTenantId,
                                    String newMemberId, String newOrgId, String tabId, Instant now, Duration ttl) {
        Route route = route(token);
        route.guard().verifyAccessToken(token, now, "openid", null);
        return route.guard().switchTenant(token, currentContextRef, newEntryId, newTenantId, newMemberId, newOrgId,
                tabId, now, ttl);
    }

    public SubmitResult submitForm(String token, String contextRef, String tabId, int expectedRevision,
                                   String forgedTenantHeader, Instant now) {
        Route route = route(token);
        route.guard().verifyAccessToken(token, now, "openid", null);
        return route.guard().submitForm(token, contextRef, tabId, expectedRevision, forgedTenantHeader, now);
    }

    public String applyLateResponse(String contextRef, String tabId, int expectedRevision, Instant now) {
        ContextData context;
        try {
            context = store.findContext(contextRef);
        } catch (StateUnavailable failure) {
            throw new GuardException("STATE_UNAVAILABLE");
        }
        if (context == null) {
            throw new GuardException("CONTEXT_STALE");
        }
        return routeByPool(context.poolId()).guard().applyLateResponse(contextRef, tabId, expectedRevision, now);
    }

    /** 在选定池上下文中执行：校验令牌签名、池声明与上下文归属后绑定路由级 ThreadLocal，并在 finally 清理。 */
    public String runInContext(String token, String contextRef, String tabId, Instant now, Supplier<String> work) {
        Route route = route(token);
        route.guard().verifyAccessToken(token, now, "openid", null);
        return route.guard().runInContext(contextRef, token, tabId, now, () -> {
            requestContext.set(route.guard().currentThreadContext());
            try {
                return work.get();
            } finally {
                requestContext.remove();
            }
        });
    }

    public TrustedContext requireTrustedContext() {
        TrustedContext context = requestContext.get();
        if (context == null) {
            throw new GuardException("CONTEXT_MISSING");
        }
        return context;
    }

    public TrustedContext currentThreadContext() {
        return requestContext.get();
    }

    public ResultView queryResult(String token, String actor, String tenantId, String action, String idemKey,
                                  String entryId, Instant now) {
        Route route = route(token);
        route.guard().verifyAccessToken(token, now, "openid", null);
        return route.guard().queryResult(actor, tenantId, action, idemKey, entryId, now);
    }

    public void startOperation(String poolId, String actor, String tenantId, String action, String idemKey,
                               Instant now, Duration ttl) {
        routeByPool(poolId).guard().startOperation(actor, tenantId, action, idemKey, now, ttl);
    }

    public ResultView advanceOperation(String poolId, String actor, String tenantId, String action, String idemKey,
                                       String newState, String resultRef, Instant now) {
        return routeByPool(poolId).guard().advanceOperation(actor, tenantId, action, idemKey, newState, resultRef, now);
    }
}
