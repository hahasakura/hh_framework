package hh.integration;

import hh.hhauthbffstarter.application.BffSession;
import hh.hhauthbffstarter.application.BffSession.RenewalDecision;
import hh.hhauthbffstarter.application.BffSession.SessionRenewalPort;
import hh.refresh.application.Refresh;
import hh.refresh.application.Refresh.InitialGrant;
import hh.refresh.application.Refresh.RefreshResponse;
import hh.refresh.application.Refresh.RotateCommand;
import hh.tokens.application.Tokens;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;

/**
 * P02 BFF 与 H09 刷新族的正式续期装配：登录成功时调用 H09 公开初始签发建立刷新族/共享会话，
 * 会话临近到期时通过 H09 公开轮换接口续期；访问令牌与刷新令牌只保存在服务端保险库
 * （按 BFF 会话标识索引），绝不进入 Cookie、前端、会话公开视图或日志。
 * 暂时故障/未知结果保留会话，只有 H09 明确 invalid_grant 才结束会话；
 * 退出时调用 H09 logout 撤销共享会话、刷新族及经 H07 公开端口撤销同会话访问令牌。
 */
public final class H09BffRenewalPort implements SessionRenewalPort {

    public record PoolClient(String clientId, String clientSecret) {
    }

    /** 服务端凭据保险库条目（仅服务端使用，禁止序列化到响应或日志）。 */
    public record ServerCredentials(String accessToken, String refreshToken) {
    }

    private final Refresh refresh;
    private final Tokens tokens;
    private final Map<String, PoolClient> clients;
    private final Duration sessionTtl;
    private final Duration renewAhead;
    private final Map<String, ServerCredentials> vault = new ConcurrentHashMap<>();
    private final AtomicLong requestSeq = new AtomicLong();

    public H09BffRenewalPort(Refresh refresh, Tokens tokens, Map<String, PoolClient> clients, Duration sessionTtl,
                             Duration renewAhead) {
        if (refresh == null || tokens == null || clients == null || sessionTtl == null || renewAhead == null
                || sessionTtl.isZero() || sessionTtl.isNegative() || renewAhead.isNegative()) {
            throw new IllegalArgumentException("renewal dependencies required");
        }
        this.refresh = refresh;
        this.tokens = tokens;
        this.clients = Map.copyOf(clients);
        this.sessionTtl = sessionTtl;
        this.renewAhead = renewAhead;
    }

    /** 取当前服务端访问令牌（仅后端调用方使用；浏览器不可见）。 */
    public ServerCredentials credentials(String sessionId) {
        return sessionId == null ? null : vault.get(sessionId);
    }

    @Override
    public void issued(BffSession session, String accessToken, String refreshToken, String scope, Instant now) {
        PoolClient client = clients.get(session.poolId());
        if (client == null) {
            throw new IllegalStateException("bff client not configured");
        }
        InitialGrant grant = refresh.issueInitial(session.poolId(), session.subject(), client.clientId(),
                scope == null || scope.isBlank() ? "openid profile" : scope, sharedSessionRef(session.poolId(), session.subject()),
                now);
        vault.put(session.sessionId(), new ServerCredentials(accessToken, grant.refreshToken()));
    }

    @Override
    public RenewalDecision renew(BffSession session, Instant now) {
        ServerCredentials credentials = vault.get(session.sessionId());
        if (credentials == null) {
            return RenewalDecision.keep("NO_SERVER_CREDENTIAL");
        }
        // 只在会话临近到期时真正轮换刷新族，避免每个业务请求都消耗一次刷新代次
        if (!now.isAfter(session.expiresAt().minus(renewAhead))) {
            return RenewalDecision.keep("NOT_DUE");
        }
        PoolClient client = clients.get(session.poolId());
        if (client == null) {
            return RenewalDecision.end("CLIENT_UNCONFIGURED");
        }
        String requestId = "bff-" + now.toEpochMilli() + "-" + requestSeq.incrementAndGet();
        RefreshResponse response = refresh.rotate(new RotateCommand(client.clientId(), client.clientSecret(),
                credentials.refreshToken(), requestId), now);
        if (response.status() == 200) {
            String newAccess = String.valueOf(response.body().get("access_token"));
            String newRefresh = String.valueOf(response.body().get("refresh_token"));
            vault.put(session.sessionId(), new ServerCredentials(newAccess, newRefresh));
            return RenewalDecision.renew(now.plus(sessionTtl), "H09_ROTATED");
        }
        if (response.status() == 400 && "invalid_grant".equals(response.error())) {
            // 刷新族被撤销/过期/确认重用：授权失效，按契约结束会话
            vault.remove(session.sessionId());
            return RenewalDecision.end("H09_INVALID_GRANT");
        }
        if (response.status() == 401) {
            return RenewalDecision.keep("H09_CLIENT_AUTH_FAILED");
        }
        if (response.status() == 409) {
            return RenewalDecision.keep("H09_REQUEST_CONFLICT");
        }
        if (response.status() == 504) {
            return RenewalDecision.keep("H09_UNKNOWN_RESULT");
        }
        return RenewalDecision.keep("H09_TEMPORARY_ERROR");
    }

    @Override
    public void ended(BffSession session, Instant now) {
        vault.remove(session.sessionId());
        // H09 推进共享会话版本、撤销刷新族，并经 H07 公开端口撤销同会话访问令牌
        refresh.logout(session.poolId(), session.subject(), now);
    }

    /** 与 H07 会话端口约定一致的共享会话引用：退出时按同一引用撤销 H07 本域访问令牌。 */
    public static String sharedSessionRef(String poolId, String subject) {
        return "sess:" + poolId + ":" + subject;
    }
}
