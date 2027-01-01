package hh.integration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.authorizationcode.application.AuthorizationCode;
import hh.authorizationcode.application.AuthorizationCode.AuthorizeOutcome;
import hh.authorizationcode.application.AuthorizationCode.AuthorizeRequest;
import hh.authorizationcode.application.AuthorizationCode.CodeGrant;
import hh.authorizationcode.application.AuthorizationCode.ClientInfo;
import hh.catalog.application.CatalogMigrations;
import hh.catalog.application.CatalogService;
import hh.directory.application.DirectoryMigrations;
import hh.directory.application.DirectoryService;
import hh.gateway.interfaces.RequestGuard;
import hh.gateway.state.JdbcGatewayStateStore;
import hh.pools.application.BindingService;
import hh.pools.application.JdbcPoolBindingStateStore;
import hh.refresh.application.Refresh;
import hh.refresh.application.Refresh.ClientCredential;
import hh.tokens.application.RsaJwtSigner;
import hh.tokens.application.Tokens;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;

/**
 * R06 跨模块集成测试基座：每个用例创建独立 PostgreSQL schema，迁移真实 H06/H07/H09/P03/P06 表结构，
 * 装配真实生产服务（授权码、令牌、刷新族、目录、网关）与平台生产装配；
 * 所有令牌均由 H07/H09 真实签发与落库，不使用理想化 JWT 或纯内存模拟数据库事务。
 */
abstract class IdentityChainBase {
    static final String ROOT = env("HH_RM_ROOT", ".");
    static final String M_URL = env("HH_RM_MIGRATOR_JDBC_URL", null);
    static final String M_USER = env("HH_RM_MIGRATOR_USER", null);
    static final String M_PASS = env("HH_RM_MIGRATOR_PASSWORD", null);
    static final String R_URL = env("HH_RM_RUNTIME_JDBC_URL", null);
    static final String R_USER = env("HH_RM_RUNTIME_USER", null);
    static final String R_PASS = env("HH_RM_RUNTIME_PASSWORD", null);

    static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    static final String POOL_A = "poolA";
    static final String POOL_B = "poolB";
    static final String ISS_A = "https://idp-a.example.invalid";
    static final String ISS_B = "https://idp-b.example.invalid";
    static final String AUD_A = "api-a.example.invalid";
    static final String AUD_B = "api-b.example.invalid";
    static final String KID_A = "kid-a";
    static final String KID_B = "kid-b";
    static final String SECRET_C1 = "secret-c1-value";
    static final String SECRET_C2 = "secret-c2-value";
    static final String SECRET_BFF = "secret-bff-p";
    static final String REDIRECT_C1 = "https://client.example.invalid/cb";
    static final String REDIRECT_BFF = "https://bff.example.invalid/bff/p/callback";
    static final String PUBLIC_ORIGIN = "https://bff.example.invalid";
    static final String TRUSTED_REMOTE = "198.51.100.7";

    static final Tokens.ClientCredential C1 = new Tokens.ClientCredential("c1", POOL_A, ISS_A, "CONFIDENTIAL",
            "salt-1", Tokens.secretHash("salt-1", SECRET_C1), Set.of("openid", "profile", "email"), Set.of(REDIRECT_C1));
    static final Tokens.ClientCredential C2 = new Tokens.ClientCredential("c2", POOL_B, ISS_B, "CONFIDENTIAL",
            "salt-2", Tokens.secretHash("salt-2", SECRET_C2), Set.of("openid", "profile", "email"), Set.of(REDIRECT_C1));
    static final Tokens.ClientCredential BFF_P = new Tokens.ClientCredential("bff-p", POOL_A, ISS_A, "CONFIDENTIAL",
            "salt-bff", Tokens.secretHash("salt-bff", SECRET_BFF), Set.of("openid", "profile"), Set.of(REDIRECT_BFF));
    static final Tokens.ClientRegistryPort TOKEN_REGISTRY = clientId -> switch (clientId) {
        case "c1" -> C1;
        case "c2" -> C2;
        case "bff-p" -> BFF_P;
        default -> null;
    };

    static final Refresh.ClientCredential REFRESH_C1 = new Refresh.ClientCredential("c1", POOL_A, "salt-1",
            Refresh.secretHash("salt-1", SECRET_C1), true);
    static final Refresh.ClientCredential REFRESH_C2 = new Refresh.ClientCredential("c2", POOL_B, "salt-2",
            Refresh.secretHash("salt-2", SECRET_C2), true);
    static final Refresh.ClientCredential REFRESH_BFF_P = new Refresh.ClientCredential("bff-p", POOL_A, "salt-bff",
            Refresh.secretHash("salt-bff", SECRET_BFF), true);
    static final Refresh.ClientRegistryPort REFRESH_REGISTRY = clientId -> switch (clientId) {
        case "c1" -> REFRESH_C1;
        case "c2" -> REFRESH_C2;
        case "bff-p" -> REFRESH_BFF_P;
        default -> null;
    };
    static final Refresh.Config REFRESH_CONFIG = Refresh.Config.of(Duration.ofSeconds(600), Duration.ofSeconds(1800),
            Duration.ofSeconds(30), Duration.ofHours(12));

    static final RsaJwtSigner.PoolKey KEY_A = RsaJwtSigner.generate(POOL_A, ISS_A, AUD_A, KID_A);
    static final RsaJwtSigner.PoolKey KEY_B = RsaJwtSigner.generate(POOL_B, ISS_B, AUD_B, KID_B);
    static final RsaJwtSigner SIGNER = new RsaJwtSigner(List.of(KEY_A, KEY_B));

    String prefix;
    String tokSchema;
    String refSchema;
    String codeSchema;
    String dirSchema;
    String gwSchema;
    String catalogSchema;
    String bffSchema;
    String bindSchema;
    Tokens tokens;
    Refresh refresh;
    AuthorizationCode authorizationCode;
    DirectoryService directory;
    CatalogService catalog;
    JdbcGatewayStateStore gatewayStore;
    final Map<String, boolean[]> subjectActive = new HashMap<>();
    Refresh.InitialGrant lastInitialGrant;

    @BeforeEach
    void setUpSchemas() throws Exception {
        prefix = "rm_" + UUID.randomUUID().toString().replace("-", "").substring(0, 10);
        tokSchema = prefix + "_tok";
        refSchema = prefix + "_ref";
        codeSchema = prefix + "_code";
        dirSchema = prefix + "_dir";
        gwSchema = prefix + "_gw";
        catalogSchema = prefix + "_cat";
        bffSchema = prefix + "_bff";
        bindSchema = prefix + "_bind";
        for (String schema : List.of(tokSchema, refSchema, codeSchema, dirSchema, gwSchema, catalogSchema, bffSchema, bindSchema)) {
            execute("CREATE SCHEMA " + schema + " AUTHORIZATION " + M_USER);
        }
        Tokens.migrate(M_URL, M_USER, M_PASS, tokSchema,
                Path.of(ROOT, "platform/identity/tokens/src/main/resources/db/migration/tokens").toString(), null);
        Refresh.migrate(M_URL, M_USER, M_PASS, refSchema,
                Path.of(ROOT, "platform/identity/refresh/src/main/resources/db/migration/refresh").toString(), null);
        AuthorizationCode.migrate(M_URL, M_USER, M_PASS, codeSchema,
                Path.of(ROOT, "platform/identity/authorization-code/src/main/resources/db/migration/authcode").toString(), null);
        DirectoryMigrations.migrate(M_URL, M_USER, M_PASS, dirSchema,
                Path.of(ROOT, "platform/identity/directory/src/main/resources/db/migration/org").toString(), null);
        CatalogMigrations.migrate(M_URL, M_USER, M_PASS, catalogSchema,
                Path.of(ROOT, "platform/identity/catalog/src/main/resources/db/migration/catalog").toString(), null);
        applyGatewaySchema();
        applySqlSchema(bffSchema, "platform/identity/integration/src/main/resources/db/migration/bff/V1__bff_state.sql");
        applySqlSchema(bindSchema, "platform/identity/pools/src/main/resources/db/migration/bindings/V1__pool_binding_state.sql");
        for (String schema : List.of(tokSchema, refSchema, codeSchema, dirSchema, gwSchema, catalogSchema, bffSchema, bindSchema)) {
            grantRuntime(schema);
        }
        authorizationCode = AuthorizationCode.of(R_URL, R_USER, R_PASS, codeSchema, h06Registry(), (pool, login, password) -> {
            if ("alice".equals(login) && "good-alice".equals(password)) {
                return "u1";
            }
            if ("bob".equals(login) && "good-bob".equals(password)) {
                return "u2";
            }
            return null;
        });
        tokens = Tokens.of(R_URL, R_USER, R_PASS, tokSchema, TOKEN_REGISTRY, new CodeExchangeAdapter(authorizationCode),
                (poolId, principalId, sessionRef, now) -> {
                    boolean[] state = subjectActive.getOrDefault(principalId, new boolean[]{true, true});
                    return new Tokens.SessionState(state[0], state[1], H09BffRenewalPort.sharedSessionRef(poolId, principalId),
                            T0.minusSeconds(60));
                }, (poolId, subject) -> {
            Map<String, Object> claims = new LinkedHashMap<>();
            if ("u1".equals(subject)) {
                claims.put("name", "Alice Zhang");
                claims.put("preferred_username", "alice");
                claims.put("email", "alice@example.com");
                claims.put("email_verified", true);
            } else {
                claims.put("name", "Bob Li");
                claims.put("preferred_username", "bob");
                claims.put("email", "bob@example.com");
                claims.put("email_verified", true);
            }
            return claims;
        }, SIGNER);
        refresh = IdentityAssembly.wireRefresh(tokens, R_URL, R_USER, R_PASS, refSchema, REFRESH_REGISTRY, REFRESH_CONFIG);
        directory = DirectoryService.of(R_URL, R_USER, R_PASS, dirSchema,
                (tenantId, memberId) -> new DirectoryService.RestoreEligibility(true, true, true, "integration"));
        gatewayStore = new JdbcGatewayStateStore(R_URL, R_USER, R_PASS, gwSchema);
        catalog = CatalogService.of(R_URL, R_USER, R_PASS, catalogSchema);
    }

    @AfterEach
    void tearDownSchemas() {
        for (String schema : List.of(tokSchema, refSchema, codeSchema, dirSchema, gwSchema, catalogSchema, bffSchema, bindSchema)) {
            try {
                execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
            } catch (Exception ignored) {
                // 清理失败不掩盖主断言
            }
        }
    }

    private AuthorizationCode.ClientRegistryPort h06Registry() {
        Map<String, ClientInfo> clients = new HashMap<>();
        clients.put("appA|test|webA", new ClientInfo("appA", "test", "webA", "c1", "CONFIDENTIAL",
                List.of(REDIRECT_C1), List.of("authorization_code"), List.of("openid", "profile", "email"),
                List.of(POOL_A), ISS_A));
        clients.put("appB|test|webB", new ClientInfo("appB", "test", "webB", "c2", "CONFIDENTIAL",
                List.of(REDIRECT_C1), List.of("authorization_code"), List.of("openid", "profile", "email"),
                List.of(POOL_B), ISS_B));
        clients.put("appBff|test|webBff", new ClientInfo("appBff", "test", "webBff", "bff-p", "CONFIDENTIAL",
                List.of(REDIRECT_BFF), List.of("authorization_code"), List.of("openid", "profile"),
                List.of(POOL_A), ISS_A));
        return (appId, env, entryId) -> clients.get(appId + "|" + env + "|" + entryId);
    }

    static final class CodeExchangeAdapter implements Tokens.CodeExchangePort {
        private final AuthorizationCode codes;

        CodeExchangeAdapter(AuthorizationCode codes) {
            this.codes = codes;
        }

        @Override
        public Tokens.RedeemedCode redeem(String clientId, String redirectUri, String code, String codeVerifier,
                                          Instant now) throws Tokens.CodeRejected {
            try {
                CodeGrant grant = codes.exchangeCode(clientId, code, redirectUri, codeVerifier, now);
                return new Tokens.RedeemedCode(grant.principalId(), grant.poolId(), grant.clientId(), grant.redirectUri(),
                        grant.scope(), grant.nonce(), H09BffRenewalPort.sharedSessionRef(grant.poolId(), grant.principalId()),
                        grant.issuer());
            } catch (AuthorizationCode.AuthorizationCodeException failure) {
                throw new Tokens.CodeRejected(failure.errorCode().name());
            }
        }
    }

    // ---------- 数据库辅助 ----------

    private static Connection connect(String url, String user, String password) throws Exception {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(url, props);
    }

    private void execute(String sql) throws Exception {
        try (Connection connection = connect(M_URL, M_USER, M_PASS); Statement statement = connection.createStatement()) {
            statement.execute(sql);
        }
    }

    private void applyGatewaySchema() throws Exception {
        applySqlSchema(gwSchema, "platform/gateway/src/main/resources/db/migration/gateway/V1__gateway_state.sql");
    }

    /** 按 schema 顺序执行生产迁移脚本（过滤注释行，供集成测试真实建表；不修改历史迁移文件）。 */
    private void applySqlSchema(String schema, String relativePath) throws Exception {
        String sql = Files.readString(Path.of(ROOT, relativePath), StandardCharsets.UTF_8);
        try (Connection connection = connect(M_URL, M_USER, M_PASS); Statement statement = connection.createStatement()) {
            statement.execute("SET search_path TO " + schema);
            StringBuilder cleaned = new StringBuilder();
            for (String line : sql.split("\\R")) {
                if (!line.trim().startsWith("--")) {
                    cleaned.append(line).append('\n');
                }
            }
            for (String part : cleaned.toString().split(";")) {
                String trimmed = part.trim();
                if (!trimmed.isEmpty()) {
                    statement.execute(trimmed);
                }
            }
        }
    }

    private void grantRuntime(String schema) throws Exception {
        try (Connection connection = connect(M_URL, M_USER, M_PASS); Statement statement = connection.createStatement()) {
            statement.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            statement.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            statement.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    // ---------- 真实授权码/换码/登录辅助 ----------

    record CodeFlow(String code, String state, String iss, String verifier, String redirectUri, String clientId,
                    String poolId, String nonce, String userId) {
    }

    CodeFlow authorize(String appId, String env, String entryId, String clientId, String poolId, String redirectUri,
                       String scope, String login, String password, String nonce, Instant now) {
        String verifier = "verifier-" + "x".repeat(40) + "-" + prefix;
        String challenge = base64Url(sha256(verifier));
        String state = "state-" + UUID.randomUUID();
        AuthorizeOutcome begin = authorizationCode.beginAuthorization(new AuthorizeRequest(appId, env, entryId, clientId,
                "code", redirectUri, scope, state, nonce, challenge, "S256", poolId), now);
        assertNotNull(begin.requestRef(), String.valueOf(begin.localError()));
        AuthorizeOutcome done = authorizationCode.completeLogin(begin.requestRef(), login, password, now.plusSeconds(1));
        assertNotNull(done.redirectUrl(), String.valueOf(done.localError()));
        Map<String, String> query = parseQuery(done.redirectUrl());
        assertNotNull(query.get("code"), done.redirectUrl());
        assertEquals(state, query.get("state"));
        String userId = ("alice".equals(login)) ? "u1" : "u2";
        return new CodeFlow(query.get("code"), state, query.get("iss"), verifier, redirectUri, clientId, poolId,
                nonce, userId);
    }

    Tokens.TokenRequest tokenRequest(CodeFlow flow, String secret) {
        Map<String, String> form = new LinkedHashMap<>();
        form.put("grant_type", "authorization_code");
        form.put("code", flow.code());
        form.put("redirect_uri", flow.redirectUri());
        form.put("code_verifier", flow.verifier());
        String raw = java.net.URLEncoder.encode(flow.clientId(), StandardCharsets.UTF_8) + ":"
                + java.net.URLEncoder.encode(secret, StandardCharsets.UTF_8);
        return new Tokens.TokenRequest("Basic " + Base64.getEncoder().encodeToString(raw.getBytes(StandardCharsets.UTF_8)), form);
    }

    /** 完整授权码换码：返回 H07 真实令牌响应，同时按约定建立 H09 初始刷新族/共享会话（与真实登录一致）。 */
    Tokens.TokenResponse login(Tokens.TokenRequest request, String poolId, String userId, String clientId, Instant now) {
        Tokens.TokenResponse response = tokens.token(request, now);
        assertTrue(response.ok(), String.valueOf(response.body()));
        String scope = String.valueOf(response.body().get("scope"));
        lastInitialGrant = refresh.issueInitial(poolId, userId, clientId, scope,
                H09BffRenewalPort.sharedSessionRef(poolId, userId), now);
        return response;
    }

    RequestGuard gateway(DomainGatewayAuthority.MemberDirectory directoryPort, DomainGatewayAuthority.EntryDirectory entryPort) {
        DomainGatewayAuthority authority = new DomainGatewayAuthority(tokens, refresh, POOL_A, directoryPort, entryPort);
        return new RequestGuard(ISS_A, AUD_A, authority, gatewayStore, Duration.ofSeconds(2));
    }

    static Map<String, String> parseQuery(String url) {
        Map<String, String> result = new LinkedHashMap<>();
        int index = url.indexOf('?');
        if (index < 0) {
            return result;
        }
        for (String pair : url.substring(index + 1).split("&")) {
            if (pair.isEmpty()) {
                continue;
            }
            int eq = pair.indexOf('=');
            String key = URLDecoder.decode(eq < 0 ? pair : pair.substring(0, eq), StandardCharsets.UTF_8);
            String value = eq < 0 ? "" : URLDecoder.decode(pair.substring(eq + 1), StandardCharsets.UTF_8);
            result.put(key, value);
        }
        return result;
    }

    static String base64Url(byte[] raw) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    static byte[] sha256(String text) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
        } catch (Exception failure) {
            throw new IllegalStateException(failure);
        }
    }

    static String env(String name, String fallback) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            if (fallback != null) {
                return fallback;
            }
            throw new IllegalStateException("missing env " + name);
        }
        return value;
    }

    static List<String> list(String... values) {
        return new ArrayList<>(List.of(values));
    }

    /** 解码 JWT 载荷（仅测试断言声明用；验签由真实 P06/H07 完成）。 */
    static Map<String, Object> jwtPayload(String jwt) {
        String[] parts = jwt.split("\\.");
        assertEquals(3, parts.length, "not a compact JWT");
        return MiniJson.parseObject(new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8));
    }

    static void assertGuardReason(String expected, Runnable action) {
        try {
            action.run();
        } catch (RequestGuard.GuardException error) {
            assertEquals(expected, error.reason());
            return;
        } catch (Throwable other) {
            throw new AssertionError("unexpected exception", other);
        }
        throw new AssertionError("expected GuardException " + expected);
    }

    // ---------- 真实 DirectoryService 租户/成员辅助 ----------

    static final class TenantFixture {
        final String tenantId;
        final hh.directory.application.DirectoryService.Caller admin;
        final String orgId;
        long revision;

        TenantFixture(String tenantId, hh.directory.application.DirectoryService.Caller admin, String orgId, long revision) {
            this.tenantId = tenantId;
            this.admin = admin;
            this.orgId = orgId;
            this.revision = revision;
        }
    }

    TenantFixture createTenant(String tenantId, String name) {
        hh.directory.application.DirectoryService.Caller platform =
                hh.directory.application.DirectoryService.Caller.platform("platform-1", "tenant:manage");
        directory.changeTenant(new DirectoryService.TenantChange(hh.directory.domain.TenantLifecycle.Action.CREATE,
                        "req-" + tenantId + "-" + prefix, tenantId, name, null),
                new DirectoryService.TenantSeed(tenantId, name, hh.directory.domain.TenantLifecycle.Quota.defaults(),
                        null, "P/u1"), platform, T0, 99);
        hh.directory.application.DirectoryService.Caller admin =
                hh.directory.application.DirectoryService.Caller.tenantAdmin("admin-" + tenantId, tenantId, "directory:manage");
        long rev = 1;
        DirectoryService.OrgView org = directory.createOrg(tenantId, "org_root", name + "-研发部", rev++, admin, T0);
        return new TenantFixture(tenantId, admin, org.orgId(), rev);
    }

    DirectoryService.MemberView addMember(TenantFixture tenant, String poolId, String principalId, String displayName) {
        DirectoryService.MemberView member = directory.createMember(tenant.tenantId, null, poolId, principalId, displayName,
                tenant.revision++, tenant.admin, T0);
        directory.assign(tenant.tenantId, member.memberId(), tenant.orgId,
                hh.directory.domain.Membership.AssignmentKind.PRIMARY, T0.minus(Duration.ofDays(1)), null,
                tenant.revision++, tenant.admin, T0);
        return member;
    }

    void dismissMember(TenantFixture tenant, String memberId, Instant at) {
        directory.dismissMember(tenant.tenantId, memberId, at, tenant.revision++, tenant.admin, at);
    }
}
