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
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * P02 BFF 与 H09 刷新族的正式续期装配：登录成功时调用 H09 公开初始签发建立刷新族/共享会话，
 * 会话临近到期时通过 H09 公开轮换接口续期；访问令牌与刷新令牌只保存在服务端凭据保险库
 * （按 BFF 会话标识索引，可由 {@link CredentialVault} 持久化到 PostgreSQL），绝不进入 Cookie、前端、会话公开视图或日志。
 * 暂时故障保留会话；未知结果记录待对账 request_id，下次续期先向 H09 对账，已应用但凭据无法找回时安全终结会话并撤销授权；
 * 退出时调用 H09 logout 撤销共享会话、刷新族及经 H07 公开端口撤销同会话访问令牌。
 */
public final class H09BffRenewalPort implements SessionRenewalPort {

    public record PoolClient(String clientId, String clientSecret) {
    }

    /** 服务端凭据保险库条目（仅服务端使用，禁止序列化到响应或日志）。 */
    public record ServerCredentials(String accessToken, String refreshToken) {
    }

    /** 服务端凭据保险库端口：生产使用 PostgreSQL 实现，内存实现仅用于单机/测试。 */
    public interface CredentialVault {
        /** 保存已确认的新凭据并清除待对账 request_id。 */
        void save(String sessionId, ServerCredentials credentials);

        ServerCredentials load(String sessionId);

        void remove(String sessionId);

        /** 记录结果未知的轮换请求，供后续请求对账。 */
        default void savePending(String sessionId, String requestId) {
        }

        default String pending(String sessionId) {
            return null;
        }

        default void clearPending(String sessionId) {
        }
    }

    /** 单机/测试内存保险库；不跨进程或重启保留。 */
    public static final class InMemoryCredentialVault implements CredentialVault {
        private final Map<String, ServerCredentials> credentials = new ConcurrentHashMap<>();
        private final Map<String, String> pending = new ConcurrentHashMap<>();

        @Override
        public void save(String sessionId, ServerCredentials entry) {
            credentials.put(sessionId, entry);
            pending.remove(sessionId);
        }

        @Override
        public ServerCredentials load(String sessionId) {
            return credentials.get(sessionId);
        }

        @Override
        public void remove(String sessionId) {
            credentials.remove(sessionId);
            pending.remove(sessionId);
        }

        @Override
        public void savePending(String sessionId, String requestId) {
            pending.put(sessionId, requestId);
        }

        @Override
        public String pending(String sessionId) {
            return pending.get(sessionId);
        }

        @Override
        public void clearPending(String sessionId) {
            pending.remove(sessionId);
        }
    }

    private final Refresh refresh;
    private final Tokens tokens;
    private final Map<String, PoolClient> clients;
    private final Duration sessionTtl;
    private final Duration renewAhead;
    private final CredentialVault vault;

    public H09BffRenewalPort(Refresh refresh, Tokens tokens, Map<String, PoolClient> clients, Duration sessionTtl,
                             Duration renewAhead) {
        this(refresh, tokens, clients, sessionTtl, renewAhead, new InMemoryCredentialVault());
    }

    public H09BffRenewalPort(Refresh refresh, Tokens tokens, Map<String, PoolClient> clients, Duration sessionTtl,
                             Duration renewAhead, CredentialVault vault) {
        if (refresh == null || tokens == null || clients == null || sessionTtl == null || renewAhead == null
                || vault == null || sessionTtl.isZero() || sessionTtl.isNegative() || renewAhead.isNegative()) {
            throw new IllegalArgumentException("renewal dependencies required");
        }
        this.refresh = refresh;
        this.tokens = tokens;
        this.clients = Map.copyOf(clients);
        this.sessionTtl = sessionTtl;
        this.renewAhead = renewAhead;
        this.vault = vault;
    }

    /** 取当前服务端访问令牌（仅后端调用方使用；浏览器不可见）。 */
    public ServerCredentials credentials(String sessionId) {
        return sessionId == null ? null : vault.load(sessionId);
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
        vault.save(session.sessionId(), new ServerCredentials(accessToken, grant.refreshToken()));
    }

    @Override
    public RenewalDecision renew(BffSession session, Instant now) {
        ServerCredentials credentials = vault.load(session.sessionId());
        if (credentials == null) {
            return RenewalDecision.keep("NO_SERVER_CREDENTIAL");
        }
        PoolClient client = clients.get(session.poolId());
        if (client == null) {
            return RenewalDecision.end("CLIENT_UNCONFIGURED");
        }
        // 未知结果对账优先于到期判断：已应用但凭据丢失时必须安全终结并撤销，禁止用旧刷新令牌重试（可能触发族重用撤销）
        String pendingRequestId = vault.pending(session.sessionId());
        if (pendingRequestId != null && !pendingRequestId.isBlank()) {
            Refresh.RequestState state;
            try {
                state = refresh.requestState(pendingRequestId);
            } catch (RuntimeException failure) {
                return RenewalDecision.keep("H09_RECONCILE_UNAVAILABLE");
            }
            if (state != null && "PROCESSING".equals(state.status())) {
                return RenewalDecision.keep("H09_RECONCILE_PROCESSING");
            }
            if (state != null && "APPLIED".equals(state.status())) {
                // 事务已提交但响应丢失，新刷新令牌无法找回：结束会话并撤销共享会话/刷新族/访问令牌，要求重新登录
                vault.remove(session.sessionId());
                try {
                    refresh.logout(session.poolId(), session.subject(), now);
                } catch (RuntimeException ignored) {
                    // 撤销失败不改变“终结本地会话”的安全结论；授权源仍有会话撤销兜底
                }
                return RenewalDecision.end("H09_UNKNOWN_APPLIED_RELOGIN_REQUIRED");
            }
            // FAILED 或记录不存在：原刷新令牌未被旋转，清除待对账标记后按正常流程判断是否到期
            vault.clearPending(session.sessionId());
        }
        // 只在会话临近到期时真正轮换刷新族，避免每个业务请求都消耗一次刷新代次
        if (!now.isAfter(session.expiresAt().minus(renewAhead))) {
            return RenewalDecision.keep("NOT_DUE");
        }
        String requestId = "bff-" + UUID.randomUUID();
        RefreshResponse response = refresh.rotate(new RotateCommand(client.clientId(), client.clientSecret(),
                credentials.refreshToken(), requestId), now);
        if (response.status() == 200) {
            String newAccess = String.valueOf(response.body().get("access_token"));
            String newRefresh = String.valueOf(response.body().get("refresh_token"));
            vault.save(session.sessionId(), new ServerCredentials(newAccess, newRefresh));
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
            if ("request_in_progress".equals(response.error())) {
                vault.savePending(session.sessionId(), requestId);
            }
            return RenewalDecision.keep("H09_REQUEST_CONFLICT");
        }
        if (response.status() == 504) {
            // 响应未知：记录 request_id，下次请求先对账，绝不重复使用旧刷新令牌盲重试
            vault.savePending(session.sessionId(), requestId);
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
