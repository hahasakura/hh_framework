package hh.gateway.interfaces;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.gateway.interfaces.RequestGuard.Claims;
import hh.gateway.interfaces.RequestGuard.ContextView;
import hh.gateway.interfaces.RequestGuard.GuardException;
import hh.gateway.interfaces.RequestGuard.IdentityClass;
import hh.gateway.interfaces.RequestGuard.KeyState;
import hh.gateway.interfaces.RequestGuard.ResultView;
import hh.gateway.interfaces.RequestGuard.SubmitResult;
import hh.gateway.interfaces.RequestGuard.TrustedContext;
import hh.gateway.state.GatewayAuthority;
import hh.gateway.state.GatewayAuthority.AuthorityUnavailable;
import hh.gateway.state.GatewayAuthority.EntryView;
import hh.gateway.state.GatewayAuthority.MemberView;
import hh.gateway.state.GatewayAuthority.SessionView;
import hh.gateway.state.GatewayAuthority.SigningKeyView;
import hh.gateway.state.GatewayStateStore;
import hh.gateway.state.GatewayStateStore.ContextData;
import hh.gateway.state.GatewayStateStore.OperationData;
import hh.gateway.state.GatewayStateStore.StateUnavailable;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.function.Executable;

/** P06 请求认证与入口隔离集成测试：真实 RSA 密钥签发核验，覆盖 AC01–AC05、V3-A05、V3-A10、EC331、EC332。 */
class RequestGuardTest {
    private static final String ISS = "https://auth.example.test";
    private static final String AUD = "hh-api";
    private static final Instant T0 = Instant.parse("2026-12-31T02:00:00Z");

    private KeyPair k1;
    private KeyPair k2;
    private RequestGuard guard;

    @BeforeEach
    void setUp() throws Exception {
        KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
        generator.initialize(2048);
        k1 = generator.generateKeyPair();
        k2 = generator.generateKeyPair();
        guard = new RequestGuard(ISS, AUD);
        guard.registerKey("k1", k1.getPublic(), KeyState.ACTIVE, null);
        guard.registerMember("m1", "sub-P", "P", "T1", "o1", false);
        guard.registerMember("m2", "sub-Q", "Q", "T2", "o2", false);
        guard.registerEntry("e1", "appA", "T1", "m1", "o1");
        guard.registerEntry("e2", "appB", "T2", "m2", "o2");
        guard.registerEntry("e3", "appA", "T1", "m1", "o1");
        // R01：同一主体 sub-P 在 T1、T2 各有一个独立成员身份，T2 使用不同成员标识与组织
        guard.registerMember("m1b", "sub-P", "P", "T2", "o2", false);
        guard.registerEntry("e4", "appC", "T2", "m1b", "o2");
    }

    private static Map<String, String> contextHeaders(ContextView view, String tabId) {
        return Map.of("X-HH-Context", view.contextRef(), "X-HH-Tab", tabId);
    }

    private String token(KeyPair pair, String kid, String alg, String typ, String sub, String pool, String tenant,
                         String client, String jti, String scope, long exp, String iss, String aud, String use) {
        String payload = "{\"iss\":\"" + iss + "\",\"aud\":\"" + aud + "\",\"sub\":\"" + sub + "\",\"pool\":\"" + pool
                + "\",\"tenant\":\"" + tenant + "\",\"client_id\":\"" + client + "\",\"jti\":\"" + jti
                + "\",\"scope\":\"" + scope + "\",\"exp\":" + exp + ",\"token_use\":\"" + use + "\"}";
        return RequestGuard.signJwt(pair.getPrivate(), kid, alg, typ, payload);
    }

    private String tokenWithoutPool(KeyPair pair, String kid, String sub, String client, String jti) {
        String payload = "{\"iss\":\"" + ISS + "\",\"aud\":\"" + AUD + "\",\"sub\":\"" + sub
                + "\",\"tenant\":\"T1\",\"client_id\":\"" + client + "\",\"jti\":\"" + jti
                + "\",\"scope\":\"openid profile\",\"exp\":" + T0.plusSeconds(600).getEpochSecond()
                + ",\"token_use\":\"access\"}";
        return RequestGuard.signJwt(pair.getPrivate(), kid, "RS256", "at+jwt", payload);
    }

    private String pToken() {
        return token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-p-" + System.nanoTime(), "openid profile", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
    }

    private String qToken() {
        return token(k1, "k1", "RS256", "at+jwt", "sub-Q", "Q", "T2", "webB", "jti-q-" + System.nanoTime(), "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
    }

    private static void assertReason(String expected, Executable call) {
        try {
            call.execute();
        } catch (GuardException error) {
            assertEquals(expected, error.reason());
            return;
        } catch (Throwable other) {
            throw new AssertionError("unexpected exception", other);
        }
        throw new AssertionError("expected GuardException " + expected);
    }

    @Test
    void ac01TabContextBoundToSubjectTenantMemberAppClientAndPool() {
        ContextView pA = guard.createContext(pToken(), "e1", "T1", "m1", "o1", "tabA", T0, Duration.ofMinutes(5));
        ContextView pB = guard.createContext(pToken(), "e3", "T1", "m1", "o1", "tabB", T0, Duration.ofMinutes(5));
        assertEquals("appA", pA.appId());
        assertEquals(1, pA.revision());
        assertTrue(!pA.contextRef().equals(pB.contextRef()));
        // T1/T2 同名部门“研发组”但租户/成员不同：Q 的令牌不能使用 P 的上下文或入口；同一令牌也不能跨租户建上下文
        ContextView qC = guard.createContext(qToken(), "e2", "T2", "m2", "o2", "tabQ", T0, Duration.ofMinutes(5));
        assertEquals("T2", qC.tenantId());
        assertReason("CONTEXT_FORBIDDEN", () -> guard.submitForm(qToken(), pA.contextRef(), "tabA", 1, null, T0.plusSeconds(1)));
        assertReason("ENTRY_FORBIDDEN", () -> guard.createContext(pToken(), "e2", "T2", "m2", "o2", "tabX", T0, Duration.ofMinutes(5)));
        assertReason("TAB_MISMATCH", () -> guard.submitForm(pToken(), pA.contextRef(), "tabB", 1, null, T0.plusSeconds(1)));
        SubmitResult ok = guard.submitForm(pToken(), pA.contextRef(), "tabA", 1, "T1", T0.plusSeconds(1));
        assertTrue(ok.applied());
        assertEquals("T1", ok.tenantId());
        // 单端授权者无法进入另一端：终端的令牌不代表成员会话
        assertReason("TAB_MISMATCH", () -> guard.submitForm(pToken(), qC.contextRef(), "tabA", 1, null, T0.plusSeconds(1)));
    }

    @Test
    void ac01NoTenantSelectionMultiEnterpriseAndContextIsolation() {
        // 尚未选择企业：登录身份合法（subject/pool 来自签名令牌），不得默认选中第一个企业/成员/组织
        TrustedContext unselected = guard.enter(pToken(), "/v1/entries", IdentityClass.MEMBER, Map.of(), true, T0,
                "openid", "webA");
        assertEquals("sub-P", unselected.subject());
        assertEquals("P", unselected.poolId());
        assertEquals("-", unselected.tenantId());
        assertEquals("-", unselected.memberId());
        assertEquals("-", unselected.appId());
        assertReason("TENANT_NOT_SELECTED", () -> guard.requireTenantContext(unselected));
        // 令牌即使带了旧式 tenant 声明也不被信任：浏览器直接给的租户头未选上下文时必须拒绝
        assertReason("FORGED_TENANT_HEADER", () -> guard.enter(pToken(), "/v1/entries", IdentityClass.MEMBER,
                Map.of("X-Tenant-Id", "T1"), true, T0, "openid", "webA"));
        // 同一主体在 T1、T2 各有一个成员身份：必须显式选择，两个标签页上下文互不影响
        ContextView tabT1 = guard.createContext(pToken(), "e1", "T1", "m1", "o1", "tabA", T0, Duration.ofMinutes(5));
        ContextView tabT2 = guard.createContext(pToken(), "e4", "T2", "m1b", "o2", "tabB", T0, Duration.ofMinutes(5));
        TrustedContext ctxT1 = guard.enter(pToken(), "/v1/member/home", IdentityClass.MEMBER,
                contextHeaders(tabT1, "tabA"), true, T0.plusSeconds(1), "openid", "webA");
        TrustedContext ctxT2 = guard.enter(pToken(), "/v1/member/home", IdentityClass.MEMBER,
                contextHeaders(tabT2, "tabB"), true, T0.plusSeconds(1), "openid", "webA");
        assertEquals("T1", ctxT1.tenantId());
        assertEquals("m1", ctxT1.memberId());
        assertEquals("appA", ctxT1.appId());
        assertEquals("T2", ctxT2.tenantId());
        assertEquals("m1b", ctxT2.memberId());
        assertEquals("appC", ctxT2.appId());
        assertTrue(!ctxT1.contextRef().equals(ctxT2.contextRef()));
        assertEquals("T1", guard.requireTenantContext(ctxT1).tenantId());
        // 上下文与标签页/主体/池强绑定：换标签页、缺标签页、换主体均拒绝
        assertReason("TAB_MISMATCH", () -> guard.enter(pToken(), "/v1/member/home", IdentityClass.MEMBER,
                contextHeaders(tabT1, "tabB"), true, T0.plusSeconds(1), "openid", "webA"));
        assertReason("TAB_MISMATCH", () -> guard.enter(pToken(), "/v1/member/home", IdentityClass.MEMBER,
                Map.of("X-HH-Context", tabT1.contextRef()), true, T0.plusSeconds(1), "openid", "webA"));
        assertReason("CONTEXT_FORBIDDEN", () -> guard.enter(qToken(), "/v1/member/home", IdentityClass.MEMBER,
                contextHeaders(tabT1, "tabA"), true, T0.plusSeconds(1), "openid", "webB"));
        // 伪造租户头与上下文冲突时拒绝；与所选上下文一致时允许
        Map<String, String> forged = Map.of("X-HH-Context", tabT1.contextRef(), "X-HH-Tab", "tabA",
                "X-Tenant-Id", "T2");
        assertReason("FORGED_TENANT_HEADER", () -> guard.enter(pToken(), "/v1/member/home", IdentityClass.MEMBER,
                forged, true, T0.plusSeconds(1), "openid", "webA"));
        Map<String, String> matching = Map.of("X-HH-Context", tabT1.contextRef(), "X-HH-Tab", "tabA",
                "X-Tenant-Id", "T1");
        assertEquals("T1", guard.enter(pToken(), "/v1/member/home", IdentityClass.MEMBER, matching, true,
                T0.plusSeconds(1), "openid", "webA").tenantId());
        // 终端/服务身份不接受成员操作上下文或浏览器租户头
        String terminal = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "", "terminalA", "jti-term-ctx", "openid",
                T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("CONTEXT_FORBIDDEN", () -> guard.enter(terminal, "/v1/terminal/home", IdentityClass.TERMINAL,
                contextHeaders(tabT1, "tabA"), true, T0.plusSeconds(1), "openid", null));
        assertReason("FORGED_TENANT_HEADER", () -> guard.enter(terminal, "/v1/terminal/home", IdentityClass.TERMINAL,
                Map.of("X-Tenant-Id", "T1"), true, T0.plusSeconds(1), "openid", null));
    }

    @Test
    void ac02TokenValidationMatrixJwksRotationAndRejections() {
        String access = pToken();
        Claims claims = guard.verifyAccessToken(access, T0.plusSeconds(1), "profile", "webA");
        assertEquals("sub-P", claims.subject());
        assertEquals("P", claims.poolId());
        // R01：缺少签名保护的 pool 声明的旧格式/伪造令牌一律拒绝，不做兼容性放行
        String legacy = tokenWithoutPool(k1, "k1", "sub-P", "webA", "jti-legacy");
        assertReason("POOL_CLAIM_MISSING", () -> guard.verifyAccessToken(legacy, T0.plusSeconds(1), "openid", "webA"));
        assertReason("POOL_CLAIM_MISSING", () -> guard.enter(legacy, "/v1/entries", IdentityClass.MEMBER, Map.of(),
                true, T0.plusSeconds(1), "openid", "webA"));
        // 签发方/受众/有效期/范围内/调用方/类型/算法/签名/撤销逐项拒绝
        String idToken = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-id", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "id");
        assertReason("WRONG_TOKEN_TYPE", () -> guard.verifyAccessToken(idToken, T0, "openid", "webA"));
        String idTyp = token(k1, "k1", "RS256", "id_token+jwt", "sub-P", "P", "T1", "webA", "jti-id2", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("WRONG_TOKEN_TYPE", () -> guard.verifyAccessToken(idTyp, T0, "openid", "webA"));
        String algNone = token(k1, "k1", "none", "at+jwt", "sub-P", "P", "T1", "webA", "jti-n", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("ALG_NOT_ALLOWED", () -> guard.verifyAccessToken(algNone, T0, "openid", "webA"));
        String hs = token(k1, "k1", "HS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-h", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("ALG_NOT_ALLOWED", () -> guard.verifyAccessToken(hs, T0, "openid", "webA"));
        String wrongIss = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-i", "openid", T0.plusSeconds(600).getEpochSecond(), "https://evil", AUD, "access");
        assertReason("ISSUER_MISMATCH", () -> guard.verifyAccessToken(wrongIss, T0, "openid", "webA"));
        String wrongAud = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-a", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, "other-api", "access");
        assertReason("AUDIENCE_MISMATCH", () -> guard.verifyAccessToken(wrongAud, T0, "openid", "webA"));
        String expired = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-e", "openid", T0.getEpochSecond(), ISS, AUD, "access");
        assertReason("TOKEN_EXPIRED", () -> guard.verifyAccessToken(expired, T0, "openid", "webA"));
        String wrongClient = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webB", "jti-c", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("CALLER_MISMATCH", () -> guard.verifyAccessToken(wrongClient, T0, "openid", "webA"));
        assertReason("INSUFFICIENT_SCOPE", () -> guard.verifyAccessToken(access, T0, "openid admin", "webA"));
        String badSig = token(k2, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-b", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("SIGNATURE_INVALID", () -> guard.verifyAccessToken(badSig, T0, "openid", "webA"));
        String unknownKid = token(k2, "kx", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-u", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("KEY_UNVERIFIABLE", () -> guard.verifyAccessToken(unknownKid, T0, "openid", "webA"));
        guard.revokeToken("jti-rev");
        String revoked = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-rev", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("TOKEN_REVOKED", () -> guard.verifyAccessToken(revoked, T0, "openid", "webA"));
        // 密钥轮换：过渡窗口内旧密钥令牌仍可核验，窗口后拒绝；新密钥立即生效
        String oldToken = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-old", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        String newToken = token(k2, "k2", "RS256", "at+jwt", "sub-P", "P", "T1", "webA", "jti-new", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("KEY_UNVERIFIABLE", () -> guard.verifyAccessToken(newToken, T0, "openid", "webA"));
        guard.rotateKey("k2", k2.getPublic(), T0, Duration.ofSeconds(30));
        assertEquals("sub-P", guard.verifyAccessToken(newToken, T0.plusSeconds(1), "openid", "webA").subject());
        assertEquals("sub-P", guard.verifyAccessToken(oldToken, T0.plusSeconds(29), "openid", "webA").subject());
        assertReason("KEY_UNVERIFIABLE", () -> guard.verifyAccessToken(oldToken, T0.plusSeconds(30), "openid", "webA"));
        guard.revokeKey("k2");
        assertReason("KEY_UNVERIFIABLE", () -> guard.verifyAccessToken(newToken, T0.plusSeconds(2), "openid", "webA"));
    }

    @Test
    void ac03ForgedTenantHeaderCrossClientInternalPathAndDisabledMemberRejected() {
        ContextView tabA = guard.createContext(pToken(), "e1", "T1", "m1", "o1", "tabA", T0, Duration.ofMinutes(5));
        TrustedContext ctx = guard.enter(pToken(), "/v1/entries", IdentityClass.MEMBER, contextHeaders(tabA, "tabA"),
                true, T0, "openid", "webA");
        assertEquals("T1", ctx.tenantId());
        // 伪造租户头不能切换企业：未选上下文或与所选上下文不一致均拒绝
        assertReason("FORGED_TENANT_HEADER", () -> guard.enter(pToken(), "/v1/entries", IdentityClass.MEMBER,
                Map.of("X-Tenant-Id", "T2"), true, T0, "openid", "webA"));
        assertReason("FORGED_TENANT_HEADER", () -> guard.enter(pToken(), "/v1/entries", IdentityClass.MEMBER,
                Map.of("X-HH-Context", tabA.contextRef(), "X-HH-Tab", "tabA", "X-Tenant-Id", "T2"), true, T0, "openid", "webA"));
        assertReason("FORGED_TENANT_HEADER", () -> guard.submitForm(pToken(),
                guard.createContext(pToken(), "e1", "T1", "m1", "o1", "tabA2", T0, Duration.ofMinutes(5)).contextRef(),
                "tabA2", 1, "T2", T0.plusSeconds(1)));
        // 跨客户端令牌
        String webBToken = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "webB", "jti-webB", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("CALLER_MISMATCH", () -> guard.enter(webBToken, "/v1/entries", IdentityClass.MEMBER, Map.of(), true, T0, "openid", "webA"));
        // 终端访问内部路径被拒
        String terminal = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "terminalA", "jti-term", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertReason("INTERNAL_PATH_FORBIDDEN", () -> guard.enter(terminal, "/internal/refresh", IdentityClass.TERMINAL, Map.of(), true, T0, "openid", null));
        // 停用成员
        RequestGuard g2 = new RequestGuard(ISS, AUD);
        g2.registerKey("k1", k1.getPublic(), KeyState.ACTIVE, null);
        g2.registerMember("m1", "sub-P", "P", "T1", "o1", true);
        assertReason("MEMBER_DISABLED", () -> g2.enter(pToken(), "/v1/entries", IdentityClass.MEMBER, Map.of(), true, T0, "openid", "webA"));
    }

    @Test
    void ac04TwoTabsSameDeptSwitchTenantOldFormAndLateResponseRejected() {
        ContextView tabA = guard.createContext(pToken(), "e1", "T1", "m1", "o1", "tabA", T0, Duration.ofMinutes(5));
        ContextView tabB = guard.createContext(qToken(), "e2", "T2", "m2", "o2", "tabB", T0, Duration.ofMinutes(5));
        // tabB 切换到另一企业 T2（Q 主体）；tabA 仍是 T1，不受最后一次切换影响
        ContextView tabB2 = guard.switchTenant(qToken(), tabB.contextRef(), "e2", "T2", "m2", "o2", "tabB", T0.plusSeconds(1), Duration.ofMinutes(5));
        assertEquals("T2", tabB2.tenantId());
        SubmitResult a = guard.submitForm(pToken(), tabA.contextRef(), "tabA", 1, null, T0.plusSeconds(2));
        assertEquals("T1", a.tenantId());
        assertEquals("sub-P", a.subject());
        // tabB 旧上下文/旧版本提交被拒（陈旧），按新版本提交成功且租户为 T2
        assertReason("CONTEXT_STALE", () -> guard.submitForm(qToken(), tabB.contextRef(), "tabB", 1, null, T0.plusSeconds(2)));
        SubmitResult b2 = guard.submitForm(qToken(), tabB2.contextRef(), "tabB", 1, null, T0.plusSeconds(2));
        assertEquals("T2", b2.tenantId());
        // 迟到响应：旧上下文与错版本被拒，不能覆盖 T2 新状态
        assertReason("CONTEXT_STALE", () -> guard.applyLateResponse(tabB.contextRef(), "tabB", 1, T0.plusSeconds(3)));
        assertReason("CONTEXT_STALE", () -> guard.applyLateResponse(tabB2.contextRef(), "tabB", 99, T0.plusSeconds(3)));
        assertEquals("T2", guard.applyLateResponse(tabB2.contextRef(), "tabB", 1, T0.plusSeconds(3)));
        // ThreadLocal 上下文 finally 清理，顺序/并发连接复用不串租户
        AtomicReference<TrustedContext> seen = new AtomicReference<>();
        String tenantSeen = guard.runInContext(tabA.contextRef(), pToken(), "tabA", T0.plusSeconds(2), () -> {
            seen.set(guard.requireTrustedContext());
            return guard.requireTrustedContext().tenantId();
        });
        assertEquals("T1", tenantSeen);
        assertEquals("T1", seen.get().tenantId());
        assertNull(guard.currentThreadContext());
        assertReason("CONTEXT_MISSING", guard::requireTrustedContext);
        guard.runInContext(tabB2.contextRef(), qToken(), "tabB", T0.plusSeconds(2), () -> {
            try {
                assertEquals("T2", guard.requireTrustedContext().tenantId());
            } finally {
                assertTrue(guard.currentThreadContext() != null);
            }
            return "T2";
        });
        assertNull(guard.currentThreadContext());
        // 过期上下文拒绝
        assertReason("CONTEXT_EXPIRED", () -> guard.submitForm(pToken(), tabA.contextRef(), "tabA", 1, null, T0.plus(Duration.ofMinutes(5))));
    }

    @Test
    void ac05PathAmbiguityInternalPathsForgedSourceHeaderAndIdentityMixRejected() {
        String member = pToken();
        String terminal = token(k1, "k1", "RS256", "at+jwt", "sub-P", "P", "T1", "terminalA", "jti-term1", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        String service = token(k1, "k1", "RS256", "at+jwt", "svc-1", "-", "-", "svc-internal", "jti-svc", "openid", T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        for (String path : new String[]{"/internal/x", "//internal/x", "/internal/../internal/x", "/internal%2fx", "/internal%2Fx", "/internal\\x", "/./internal/x"}) {
            assertReason(path.equals("//internal/x") || path.contains("..") || path.contains("%") || path.contains("\\") || path.contains("/./") ? "PATH_AMBIGUOUS" : "INTERNAL_PATH_FORBIDDEN",
                    () -> guard.enter(terminal, path, IdentityClass.MEMBER, Map.of(), true, T0, "openid", null));
        }
        assertReason("INTERNAL_PATH_FORBIDDEN", () -> guard.enter(member, "/internal/ops", IdentityClass.MEMBER, Map.of(), true, T0, "openid", null));
        // 公开接口显式登记路径可访问：未选企业返回合法登录态，选企业后由服务端上下文解析租户
        TrustedContext unselected = guard.enter(member, "/v1/entries", IdentityClass.MEMBER, Map.of(), true, T0, "openid", "webA");
        assertEquals("-", unselected.tenantId());
        ContextView memberCtx = guard.createContext(member, "e1", "T1", "m1", "o1", "tabA", T0, Duration.ofMinutes(5));
        TrustedContext ctx = guard.enter(member, "/v1/entries", IdentityClass.MEMBER, contextHeaders(memberCtx, "tabA"),
                true, T0, "openid", "webA");
        assertEquals("T1", ctx.tenantId());
        // 外部伪造内部身份头被拒
        assertReason("FORGED_INTERNAL_IDENTITY", () -> guard.enter(service, "/internal/ops", IdentityClass.SERVICE,
                Map.of("X-Internal-Source", "true"), true, T0, "openid", null));
        // 内部调用身份类别不匹配
        assertReason("IDENTITY_CLASS_MISMATCH", () -> guard.enter(terminal, "/v1/member/home", IdentityClass.MEMBER, Map.of(), true, T0, "openid", null));
        // 协议端点独立校验（无标签上下文、仍校验令牌）
        TrustedContext oauth = guard.enter(member, "/oauth2/token", IdentityClass.MEMBER, Map.of(), true, T0, "openid", null);
        assertEquals("protocol", oauth.appId());
        assertReason("INSUFFICIENT_SCOPE", () -> guard.enter(member, "/oauth2/token", IdentityClass.MEMBER, Map.of(), true, T0, "openid payments", null));
        // 内部服务调用允许内部路径，但跨模块本地调用必须有受信上下文
        TrustedContext internal = guard.enter(service, "/internal/ops", IdentityClass.SERVICE, Map.of(), false, T0, "openid", null);
        assertEquals("svc-1", internal.subject());
        assertReason("CONTEXT_MISSING", guard::requireTrustedContext);
    }

    @Test
    void ec331ResultQueryFiveStatesAndTenantEntryPermissionRejected() {
        guard.startOperation("m1", "T1", "grant", "key-processing", T0, Duration.ofHours(1));
        ResultView processing = guard.queryResult("m1", "T1", "grant", "key-processing", "e1", T0.plusSeconds(1));
        assertEquals("processing", processing.state().toLowerCase());
        assertTrue(!processing.terminal());
        assertNull(processing.resultRef());
        // 换租户、换入口、错主体均拒绝
        assertReason("WRONG_CALLER", () -> guard.queryResult("m1", "T2", "grant", "key-processing", null, T0));
        assertReason("WRONG_CALLER", () -> guard.queryResult("m2", "T2", "grant", "key-processing", "e2", T0));
        assertReason("ENTRY_FORBIDDEN", () -> guard.queryResult("m1", "T1", "grant", "key-processing", "eX", T0));
        assertReason("WRONG_CALLER", () -> guard.queryResult("m1", "T1", "grant", "key-processing", "e2", T0));
    }

    @Test
    void ec332P06Api086FiveStatesTerminalWrongCallerExpiredUnknownNoKeySwitch() {
        // processing
        guard.startOperation("m1", "T1", "grant", "k-proc", T0, Duration.ofSeconds(60));
        assertEquals("PROCESSING", guard.queryResult("m1", "T1", "grant", "k-proc", "e1", T0.plusSeconds(1)).state());
        // unknown（处理方失联）且未决时禁止换键重试，同主体原键可查
        guard.startOperation("m1", "T1", "grant", "k-unknown", T0, Duration.ofSeconds(60));
        ResultView unk = guard.advanceOperation("m1", "T1", "grant", "k-unknown", "UNKNOWN", null, T0.plusSeconds(2));
        assertEquals("UNKNOWN", unk.state());
        assertTrue(!unk.terminal());
        assertReason("UNKNOWN_KEY_MUST_RECONCILE", () -> guard.queryResult("m1", "T1", "grant", "k-new-retry", "e1", T0.plusSeconds(3)));
        // applied：终态字段 result_ref 不可变
        ResultView applied = guard.advanceOperation("m1", "T1", "grant", "k-proc", "APPLIED", "res-1", T0.plusSeconds(4));
        assertEquals("APPLIED", applied.state());
        assertEquals("res-1", applied.resultRef());
        assertTrue(applied.terminal());
        assertReason("TERMINAL_IMMUTABLE", () -> guard.advanceOperation("m1", "T1", "grant", "k-proc", "FAILED", null, T0.plusSeconds(5)));
        // failed
        guard.startOperation("m1", "T1", "grant", "k-failed", T0, Duration.ofSeconds(60));
        ResultView failed = guard.advanceOperation("m1", "T1", "grant", "k-failed", "FAILED", null, T0.plusSeconds(4));
        assertEquals("FAILED", failed.state());
        assertTrue(failed.terminal());
        assertNull(failed.resultRef());
        // expired：未决超期进入终态不可再推进
        guard.startOperation("m1", "T1", "grant", "k-exp", T0, Duration.ofSeconds(10));
        ResultView exp = guard.queryResult("m1", "T1", "grant", "k-exp", "e1", T0.plusSeconds(11));
        assertEquals("EXPIRED", exp.state());
        assertTrue(exp.terminal());
        assertNull(exp.resultRef());
        assertReason("TERMINAL_IMMUTABLE", () -> guard.advanceOperation("m1", "T1", "grant", "k-exp", "APPLIED", "late", T0.plusSeconds(12)));
        // wrong-caller：错主体/错租户/其他入口拒绝
        assertReason("WRONG_CALLER", () -> guard.queryResult("m2", "T2", "grant", "k-proc", "e2", T0.plusSeconds(5)));
        assertReason("WRONG_CALLER", () -> guard.advanceOperation("m2", "T2", "grant", "k-proc", "APPLIED", "x", T0.plusSeconds(5)));
        // same-key：同主体同键可重复查询，未知原键仍可查
        ResultView again = guard.queryResult("m1", "T1", "grant", "k-proc", "e1", T0.plusSeconds(5));
        assertEquals("APPLIED", again.state());
        assertEquals("res-1", again.resultRef());
        assertEquals("UNKNOWN", guard.queryResult("m1", "T1", "grant", "k-unknown", "e1", T0.plusSeconds(5)).state());
    }

    // ---------- R04：多副本共享权威状态/共享存储/缓存失效/重启恢复/并发 ----------

    @Test
    void ac04SharedAuthorityStoreTwoReplicasCacheInvalidationRestartAndConcurrency() throws Exception {
        hh.gateway.state.InMemoryGatewayAuthority authority = new hh.gateway.state.InMemoryGatewayAuthority();
        authority.registerKey("k1", k1.getPublic(), "ACTIVE", null);
        authority.registerMember("m1", "sub-P", "P", "T1", "o1", false);
        authority.registerEntry("e1", "appA", "T1", "m1", "o1");
        hh.gateway.state.InMemoryGatewayStateStore store = new hh.gateway.state.InMemoryGatewayStateStore();
        Duration staleness = Duration.ofSeconds(5);
        RequestGuard replicaA = new RequestGuard(ISS, AUD, authority, store, staleness);
        RequestGuard replicaB = new RequestGuard(ISS, AUD, authority, store, staleness);
        // 副本 A 创建标签页上下文，副本 B 与重启后的副本 C 都能从共享存储读取并校验
        ContextView tabA = replicaA.createContext(pToken(), "e1", "T1", "m1", "o1", "tabA", T0, Duration.ofMinutes(10));
        assertEquals("T1", replicaB.submitForm(pToken(), tabA.contextRef(), "tabA", 1, null, T0.plusSeconds(1)).tenantId());
        RequestGuard replicaC = new RequestGuard(ISS, AUD, authority, store, staleness);
        assertEquals("T1", replicaC.submitForm(pToken(), tabA.contextRef(), "tabA", 1, null, T0.plusSeconds(1)).tenantId());
        assertEquals("T1", replicaC.applyLateResponse(tabA.contextRef(), "tabA", 1, T0.plusSeconds(1)));
        // 两个副本并发推进同一操作原键：只有一个成功，状态唯一且可查询
        replicaA.startOperation("m1", "T1", "grant", "k-race", T0, Duration.ofHours(1));
        java.util.concurrent.CountDownLatch go = new java.util.concurrent.CountDownLatch(1);
        java.util.concurrent.ExecutorService pool = java.util.concurrent.Executors.newFixedThreadPool(2);
        try {
            java.util.concurrent.Future<String> first = pool.submit(() -> {
                go.await();
                try {
                    replicaA.advanceOperation("m1", "T1", "grant", "k-race", "APPLIED", "res-A", T0.plusSeconds(2));
                    return "A-OK";
                } catch (GuardException error) {
                    return "A-" + error.reason();
                }
            });
            java.util.concurrent.Future<String> second = pool.submit(() -> {
                go.await();
                try {
                    replicaB.advanceOperation("m1", "T1", "grant", "k-race", "FAILED", null, T0.plusSeconds(2));
                    return "B-OK";
                } catch (GuardException error) {
                    return "B-" + error.reason();
                }
            });
            go.countDown();
            String a = first.get(10, java.util.concurrent.TimeUnit.SECONDS);
            String b = second.get(10, java.util.concurrent.TimeUnit.SECONDS);
            assertTrue(a.endsWith("OK") ^ b.endsWith("OK"), "并发推进只能一个成功: " + a + "/" + b);
            ResultView finalView = replicaC.queryResult("m1", "T1", "grant", "k-race", "e1", T0.plusSeconds(3));
            assertTrue(finalView.terminal());
            if (a.endsWith("OK")) {
                assertEquals("APPLIED", finalView.state());
                assertEquals("res-A", finalView.resultRef());
            } else {
                assertEquals("FAILED", finalView.state());
            }
        } finally {
            pool.shutdownNow();
        }
        // 缓存失效上限：成员停用/令牌撤销/会话版本变化在 staleness 窗口后生效（权威源为唯一事实）
        authority.registerMember("m1", "sub-P", "P", "T1", "o1", true);
        // 同窗口内（缓存加载于 T0，T0+3 未超 5 秒）副本仍使用本地可重建缓存；超过 staleness 后按原键重载并拒绝
        assertTrue(replicaA.submitForm(pToken(), tabA.contextRef(), "tabA", 1, null, T0.plusSeconds(3)).applied());
        assertReason("MEMBER_DISABLED", () -> replicaA.submitForm(pToken(), tabA.contextRef(), "tabA", 1, null,
                T0.plusSeconds(7)));
        String revokedJti = "jti-cache-check";
        String token = token(k1, "k1", "RS256", "at+jwt", "svc-1", "P", "-", "svc-client", revokedJti, "openid",
                T0.plusSeconds(600).getEpochSecond(), ISS, AUD, "access");
        assertEquals("svc-1", replicaA.verifyAccessToken(token, T0.plusSeconds(7), "openid", "svc-client").subject());
        authority.revokeToken(revokedJti);
        assertEquals("svc-1", replicaA.verifyAccessToken(token, T0.plusSeconds(9), "openid", "svc-client").subject());
        assertReason("TOKEN_REVOKED", () -> replicaA.verifyAccessToken(token, T0.plusSeconds(13), "openid", "svc-client"));
        // 成员恢复后新上下文可用；会话版本推进：旧标签页上下文失效（CONTEXT_STALE），必须重新选择企业
        authority.registerMember("m1", "sub-P", "P", "T1", "o1", false);
        authority.setSession("P", "sub-P", 2, false, T0.plusSeconds(3600));
        assertReason("CONTEXT_STALE", () -> replicaB.submitForm(pToken(), tabA.contextRef(), "tabA", 1, null,
                T0.plusSeconds(12)));
        ContextView fresh = replicaB.createContext(pToken(), "e1", "T1", "m1", "o1", "tabA", T0.plusSeconds(12),
                Duration.ofMinutes(10));
        assertEquals("T1", replicaA.submitForm(pToken(), fresh.contextRef(), "tabA", 1, null, T0.plusSeconds(13)).tenantId());
        // 会话撤销：退出/撤销后按权威状态拒绝
        authority.setSession("P", "sub-P", 3, true, T0.plusSeconds(3600));
        assertReason("SESSION_REVOKED", () -> replicaA.enter(pToken(), "/v1/member/home", IdentityClass.MEMBER,
                contextHeaders(fresh, "tabA"), true, T0.plusSeconds(19), "openid", "webA"));
        // 存储重启恢复：新实例读取共享表中的既有操作与上下文（操作仍可对账）
        RequestGuard replicaD = new RequestGuard(ISS, AUD, authority, store, staleness);
        assertTrue(replicaD.queryResult("m1", "T1", "grant", "k-race", "e1", T0.plusSeconds(20)).terminal());
    }

    @Test
    void ac05AuthorityAndStateStoreUnavailableFailClosed() throws Exception {
        hh.gateway.state.GatewayAuthority broken = new hh.gateway.state.GatewayAuthority() {
            @Override
            public java.util.List<SigningKeyView> signingKeys() {
                throw new AuthorityUnavailable("UPSTREAM_DOWN");
            }

            @Override
            public boolean tokenRevoked(String poolId, String jti) {
                throw new AuthorityUnavailable("UPSTREAM_DOWN");
            }

            @Override
            public SessionView session(String poolId, String subject) {
                throw new AuthorityUnavailable("UPSTREAM_DOWN");
            }

            @Override
            public java.util.List<MemberView> members(String poolId, String subject) {
                throw new AuthorityUnavailable("UPSTREAM_DOWN");
            }

            @Override
            public EntryView entry(String entryId) {
                throw new AuthorityUnavailable("UPSTREAM_DOWN");
            }
        };
        RequestGuard unavailable = new RequestGuard(ISS, AUD, broken, new hh.gateway.state.InMemoryGatewayStateStore());
        assertReason("AUTHORITY_UNAVAILABLE", () -> unavailable.verifyAccessToken(pToken(), T0, "openid", "webA"));
        // 共享存储写入/读取不可用：失败关闭，不降级放权
        hh.gateway.state.GatewayAuthority ok = new hh.gateway.state.InMemoryGatewayAuthority();
        ((hh.gateway.state.InMemoryGatewayAuthority) ok).registerKey("k1", k1.getPublic(), "ACTIVE", null);
        ((hh.gateway.state.InMemoryGatewayAuthority) ok).registerMember("m1", "sub-P", "P", "T1", "o1", false);
        ((hh.gateway.state.InMemoryGatewayAuthority) ok).registerEntry("e1", "appA", "T1", "m1", "o1");
        hh.gateway.state.GatewayStateStore brokenStore = new hh.gateway.state.GatewayStateStore() {
            private final StateUnavailable down = new StateUnavailable("DB_DOWN", new RuntimeException("down"));

            @Override
            public ContextData findContext(String contextRef) {
                throw down;
            }

            @Override
            public void saveContext(ContextData context) {
                throw down;
            }

            @Override
            public boolean supersedeContext(String contextRef) {
                throw down;
            }

            @Override
            public OperationData findOperation(String idemKey) {
                throw down;
            }

            @Override
            public void saveOperation(OperationData operation) {
                throw down;
            }

            @Override
            public boolean compareAndSetOperation(String idemKey, String expectedState, String expectedResultRef,
                                                  OperationData next) {
                throw down;
            }

            @Override
            public boolean hasOpenUnknown(String actor, String tenantId, String action, Instant now) {
                throw down;
            }
        };
        RequestGuard noStore = new RequestGuard(ISS, AUD, ok, brokenStore);
        assertReason("STATE_UNAVAILABLE", () -> noStore.createContext(pToken(), "e1", "T1", "m1", "o1", "tabA", T0,
                Duration.ofMinutes(5)));
        assertReason("STATE_UNAVAILABLE", () -> noStore.startOperation("m1", "T1", "grant", "k1", T0, Duration.ofHours(1)));
    }
}
