package hh.contracts.api;

import hh.contracts.api.IdentityContract.BindingMode;
import hh.contracts.api.IdentityContract.BindingSyncRequest;
import hh.contracts.api.IdentityContract.BindingSyncResult;
import hh.contracts.api.IdentityContract.CallbackKind;
import hh.contracts.api.IdentityContract.ClientKind;
import hh.contracts.api.IdentityContract.ClientPolicy;
import hh.contracts.api.IdentityContract.ContractException;
import hh.contracts.api.IdentityContract.EntryRegistration;
import hh.contracts.api.IdentityContract.ErrorCode;
import hh.contracts.api.IdentityContract.ExternalIdentity;
import hh.contracts.api.IdentityContract.GrantType;
import hh.contracts.api.IdentityContract.IdentityResolution;
import hh.contracts.api.IdentityContract.Issuer;
import hh.contracts.api.IdentityContract.LoginMode;
import hh.contracts.api.IdentityContract.PkceMethod;
import hh.contracts.api.IdentityContract.PoolDefinition;
import hh.contracts.api.IdentityContract.PoolId;
import hh.contracts.api.IdentityContract.PoolSubject;
import hh.contracts.api.IdentityContract.ProductRegistration;
import hh.contracts.api.IdentityContract.ProviderException;
import hh.contracts.api.IdentityContract.ProviderFailureClass;
import hh.contracts.api.IdentityContract.ProviderPort;
import hh.contracts.api.IdentityContract.SessionPolicy;
import hh.contracts.api.IdentityContract.TenantMembership;
import hh.contracts.api.IdentityContract.TenantSwitch;
import hh.contracts.api.IdentityContract.TrustPolicy;
import hh.security.api.PrincipalKind;
import hh.security.api.TrustedContext;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Method;
import java.net.URI;
import java.time.Instant;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class IdentityContractTest {

    private static final String ISSUER_P = "https://id.example.invalid/P";
    private static final String ISSUER_Q = "https://id.example.invalid/Q";
    private static final Instant NOW = Instant.parse("2026-12-31T00:00:00Z");

    private static PoolDefinition pool(String id) {
        TrustPolicy trust = new TrustPolicy("tp-" + id, Set.of(ISSUER_P), false);
        return new PoolDefinition(PoolId.of(id), Issuer.of(ISSUER_P), trust, true);
    }

    private static PoolDefinition poolQ() {
        TrustPolicy trust = new TrustPolicy("tp-Q", Set.of(ISSUER_Q), false);
        return new PoolDefinition(PoolId.of("Q"), Issuer.of(ISSUER_Q), trust, true);
    }

    private static SessionPolicy session() {
        return new SessionPolicy(300, 600, 900, 86400, 1800, 86400, 3600, 60);
    }

    private static EntryRegistration entry(String entryId, String env, String appId, String origin) {
        return new EntryRegistration(entryId, env, appId, URI.create(origin), LoginMode.DEFAULT, false);
    }

    private static EntryRegistration localDevEntry(String entryId, String appId) {
        return new EntryRegistration(entryId, "local-dev", appId, URI.create("http://localhost:3000"),
                LoginMode.DEFAULT, true);
    }

    private static ClientPolicy bff(String entryId, String appId, String clientId, String env,
                                    String callback, String logout, Set<PoolId> pools, int version) {
        return new ClientPolicy(entryId, clientId, env, ClientKind.BFF, appId,
                List.of(URI.create(callback)), List.of(URI.create(logout)),
                "hh-api", Set.of("openid", "profile"), pools,
                Set.of(GrantType.AUTHORIZATION_CODE), Set.of(PkceMethod.S256),
                true, "vault://iam/" + clientId, true, session(), version);
    }

    private static ClientPolicy publicClient(String entryId, String appId, String clientId, String env,
                                             String callback, String logout, Set<PoolId> pools, int version) {
        return new ClientPolicy(entryId, clientId, env, ClientKind.PUBLIC, appId,
                List.of(URI.create(callback)), List.of(URI.create(logout)),
                "hh-api", Set.of("openid"), pools,
                Set.of(GrantType.AUTHORIZATION_CODE), Set.of(PkceMethod.S256),
                false, null, true, session(), version);
    }

    private static ClientPolicy serviceClient(String entryId, String appId, String clientId, String env) {
        return new ClientPolicy(entryId, clientId, env, ClientKind.SERVICE, appId,
                List.of(), List.of(), "hh-api", Set.of("orders.read"), Set.of(),
                Set.of(GrantType.CLIENT_CREDENTIALS), Set.of(),
                true, "vault://iam/" + clientId, false, session(), 1);
    }

    private static EntryRegistration entryA() {
        return entry("webA", "test", "A", "https://a.example.invalid");
    }

    private static EntryRegistration entryAPublic() {
        return entry("webA-public", "test", "A", "https://m.example.invalid");
    }

    private static ClientPolicy bffA() {
        return bff("webA", "A", "c-webA", "test", "https://a.example.invalid/callbacks",
                "https://a.example.invalid/logout", Set.of(PoolId.of("P")), 1);
    }

    private static ClientPolicy publicA() {
        return publicClient("webA-public", "A", "c-mobileA", "test", "https://m.example.invalid/callback",
                "https://m.example.invalid/logout", Set.of(PoolId.of("P")), 1);
    }

    private static ProductRegistration product(String appId, Set<PoolId> pools) {
        return new ProductRegistration(appId, "产品" + appId, "team1", true, pools, 1);
    }

    private static void assertCode(ErrorCode code, Runnable action) {
        ContractException ex = assertThrows(ContractException.class, action::run);
        assertEquals(code, ex.code(), ex.getMessage());
    }

    // ---------- AC01 ----------

    @Test
    void AC01_two_clients_same_product_public_bff_and_pool_isolation() {
        List<EntryRegistration> entries = List.of(entryA(), entryAPublic());
        List<ClientPolicy> policies = List.of(bffA(), publicA());
        IdentityContract.validateProduct(product("A", Set.of(PoolId.of("P"))), entries, policies);
        assertEquals(ClientKind.BFF, IdentityContract.resolveClientPolicy("webA", "test", policies).kind());
        assertEquals(ClientKind.PUBLIC, IdentityContract.resolveClientPolicy("webA-public", "test", policies).kind());
        assertEquals(2, policies.size());
    }

    @Test
    void AC01_dual_pool_b_allows_p_q_but_a_rejects_q() {
        ProductRegistration productB = product("B", Set.of(PoolId.of("P"), PoolId.of("Q")));
        EntryRegistration entryB = entry("webB", "test", "B", "https://b.example.invalid");
        ClientPolicy bffB = bff("webB", "B", "c-webB", "test", "https://b.example.invalid/callbacks",
                "https://b.example.invalid/logout", Set.of(PoolId.of("P"), PoolId.of("Q")), 1);
        IdentityContract.validateProduct(productB, List.of(entryB), List.of(bffB));

        ClientPolicy escalated = bff("webA", "A", "c-webA", "test", "https://a.example.invalid/callbacks",
                "https://a.example.invalid/logout", Set.of(PoolId.of("P"), PoolId.of("Q")), 1);
        assertCode(ErrorCode.POOL_BINDING_ESCALATION,
                () -> IdentityContract.validateProduct(product("A", Set.of(PoolId.of("P"))),
                        List.of(entryA()), List.of(escalated)));
    }

    @Test
    void AC01_same_account_switches_tenants_with_distinct_member_ids() {
        PoolDefinition poolP = pool("P");
        PoolSubject subject = IdentityContract.mapPoolSubject(poolP, Issuer.of(ISSUER_P), "sub-1");
        List<TenantMembership> memberships = List.of(
                new TenantMembership("T1", "m-t1", subject, true),
                new TenantMembership("T2", "m-t2", subject, true));
        TenantSwitch switched = IdentityContract.switchTenant(memberships, subject, "T1", "T2", NOW);
        assertEquals("m-t1", switched.from_member_id());
        assertEquals("m-t2", switched.to_member_id());
        assertNotEquals(switched.from_member_id(), switched.to_member_id());
        assertEquals(subject, switched.subject());
    }

    @Test
    void AC01_service_identity_cannot_as_user() {
        TrustedContext service = new TrustedContext("req-1", "trace-1", "A", "svc-entry", "svc-client",
                null, null, null, PrincipalKind.SERVICE, null, null, null, "config.reconcile",
                1, "ctx-svc", NOW.plusSeconds(300));
        assertFalse(service.isUser());
        EntryRegistration entry = entry("svc-entry", "test", "A", "https://svc.example.invalid");
        PoolDefinition poolP = pool("P");
        ProductRegistration productA = product("A", Set.of(PoolId.of("P")));
        List<TenantMembership> memberships = List.of(
                new TenantMembership("T1", "m-t1", IdentityContract.mapPoolSubject(poolP, Issuer.of(ISSUER_P), "sub-1"), true));
        assertCode(ErrorCode.SERVICE_AS_USER_REJECTED, () -> IdentityContract.createContextResponse(
                service, new IdentityContract.ContextRequest("svc-entry", "T1", "m-t1", "o1"),
                NOW, poolP, memberships, entry, productA, "ctx-1"));
        ClientPolicy servicePolicy = serviceClient("svc-entry", "A", "svc-client", "test");
        PoolSubject subject = IdentityContract.mapPoolSubject(poolP, Issuer.of(ISSUER_P), "sub-1");
        assertCode(ErrorCode.SERVICE_AS_USER_REJECTED, () -> IdentityContract.validateUserDelegation(
                servicePolicy, PrincipalKind.USER, Set.of("orders.read"), subject));
        IllegalArgumentException ex = assertThrows(IllegalArgumentException.class, () -> new TrustedContext(
                "req-1", "trace-1", "A", "webA", "c-webA", ISSUER_P, "P", "u-1",
                PrincipalKind.SERVICE, "T1", "m-1", "o-1", "probe", 1, "ctx-1", NOW));
        assertTrue(ex.getMessage().contains("SERVICE_AS_USER_REJECTED"));
    }

    @Test
    void AC01_issuer_plus_sub_maps_stably_and_untrusted_issuer_rejected() {
        PoolDefinition poolP = pool("P");
        PoolSubject first = IdentityContract.mapPoolSubject(poolP, Issuer.of(ISSUER_P), "sub-1");
        PoolSubject second = IdentityContract.mapPoolSubject(poolP, Issuer.of(ISSUER_P + "/"), "sub-1");
        assertEquals(first, second);
        assertCode(ErrorCode.ISSUER_MISMATCH,
                () -> IdentityContract.mapPoolSubject(poolP, Issuer.of(ISSUER_Q), "sub-1"));
        assertCode(ErrorCode.UNTRUSTED_ISSUER, () -> new PoolDefinition(PoolId.of("P"), Issuer.of(ISSUER_Q),
                new TrustPolicy("tp", Set.of(ISSUER_P), false), true));
        PoolDefinition disabled = new PoolDefinition(PoolId.of("P"), Issuer.of(ISSUER_P),
                new TrustPolicy("tp", Set.of(ISSUER_P), false), false);
        assertCode(ErrorCode.POOL_DISABLED,
                () -> IdentityContract.mapPoolSubject(disabled, Issuer.of(ISSUER_P), "sub-1"));
    }

    @Test
    void AC01_t1_t2_same_dept_names_isolated_and_context_rules() {
        PoolDefinition poolP = pool("P");
        PoolSubject subject = IdentityContract.mapPoolSubject(poolP, Issuer.of(ISSUER_P), "sub-1");
        List<TenantMembership> memberships = List.of(
                new TenantMembership("T1", "m-t1", subject, true),
                new TenantMembership("T2", "m-t2", subject, true));
        List<EntryRegistration> entries = List.of(entryA(), entryAPublic());
        List<ClientPolicy> policies = List.of(bffA(), publicA());
        ProductRegistration productA = product("A", Set.of(PoolId.of("P")));
        TrustedContext trustedT1 = new TrustedContext("req-1", "trace-1", "A", "webA", "c-webA",
                ISSUER_P, "P", subject.user_id(), PrincipalKind.USER, "T1", "m-t1", "dept-shared",
                "labels", 3, "ctx-ref", NOW.plusSeconds(300));
        IdentityContract.ContextResponse t1 = IdentityContract.createContextResponse(
                trustedT1, new IdentityContract.ContextRequest("webA", "T1", "m-t1", "dept-shared"),
                NOW, poolP, memberships, entries.get(0), productA, "ctx-1");
        assertEquals("ctx-1", t1.context_ref());
        assertEquals("A", t1.app_id());
        assertEquals(3, t1.revision());
        TrustedContext trustedT2 = new TrustedContext("req-2", "trace-2", "A", "webA-public", "c-mobileA",
                ISSUER_P, "P", subject.user_id(), PrincipalKind.USER, "T2", "m-t2", "dept-shared",
                "labels", 1, "ctx-ref2", NOW.plusSeconds(300));
        IdentityContract.ContextResponse t2 = IdentityContract.createContextResponse(
                trustedT2, new IdentityContract.ContextRequest("webA-public", "T2", "m-t2", "dept-shared"),
                NOW, poolP, memberships, entries.get(1), productA, "ctx-2");
        assertEquals("T2", t2.context_ref().equals("ctx-2") ? "T2" : "bad");
        assertCode(ErrorCode.CONTEXT_EXPIRED, () -> IdentityContract.createContextResponse(
                trustedT1, new IdentityContract.ContextRequest("webA", "T1", "m-t1", "dept-shared"),
                NOW.plusSeconds(300), poolP, memberships, entries.get(0), productA, "ctx-3"));
        assertCode(ErrorCode.CONTEXT_SUBJECT_MISMATCH, () -> IdentityContract.createContextResponse(
                trustedT1, new IdentityContract.ContextRequest("webA", "T2", "m-t2", "dept-shared"),
                NOW, poolP, memberships, entries.get(0), productA, "ctx-4"));
    }

    @Test
    void AC01_protocol_matrix_commands_modes_and_audit_version() {
        var endpoints = IdentityContract.protocolEndpoints();
        assertEquals(9, endpoints.size());
        assertEquals(Set.of("OI01", "OI02", "OI03", "OI04", "OI05", "OI06", "OI07", "OI08", "OI09"),
                endpoints.keySet());
        assertEquals("/.well-known/openid-configuration", endpoints.get("OI01").path());
        assertEquals("/oauth2/jwks", endpoints.get("OI02").path());
        assertEquals("/oauth2/authorize", endpoints.get("OI03").path());
        assertEquals("/oauth2/token", endpoints.get("OI04").path());
        assertEquals("/oauth2/userinfo", endpoints.get("OI05").path());
        assertEquals("/oauth2/revoke", endpoints.get("OI08").path());
        assertEquals("/oauth2/end-session", endpoints.get("OI09").path());
        assertTrue(IdentityContract.accountCommands().containsKey("account.create"));
        assertTrue(IdentityContract.accountCommands().containsKey("credential.change_password"));
        assertTrue(IdentityContract.accountCommands().containsKey("factor.enroll"));
        assertEquals(Set.of("DEFAULT", "THEME", "CUSTOM"), IdentityContract.loginModes().keySet());
        assertEquals("1.0", IdentityContract.AUTH_AUDIT_EVENT_VERSION);
        assertEquals("1.0.0", IdentityContract.CONTRACT_VERSION);
        var event = IdentityContract.auditEvent(IdentityContract.AuditEventType.LOGIN_SUCCEEDED,
                "req-1", "u-1", "P", "SUCCESS", NOW);
        assertEquals(IdentityContract.AUTH_AUDIT_EVENT_VERSION, event.version());
    }

    @Test
    void AC01_binding_sync_preview_apply_expected_version() {
        List<EntryRegistration> entries = List.of(entryA());
        List<ClientPolicy> policies = List.of(bffA());
        ProductRegistration productA = product("A", Set.of(PoolId.of("P")));
        BindingSyncResult matched = IdentityContract.validateBindingSync(productA, entries, policies,
                new BindingSyncRequest("A", "test", "c-webA", List.of(PoolId.of("P")),
                        List.of(PoolId.of("P")), BindingMode.PREVIEW, 1));
        assertEquals("MATCHED", matched.status());
        assertEquals(1, matched.version());
        assertFalse(matched.applied());

        BindingSyncResult previewRemove = IdentityContract.validateBindingSync(productA, entries, policies,
                new BindingSyncRequest("A", "test", "c-webA", List.of(PoolId.of("P")),
                        List.of(), BindingMode.PREVIEW, 1));
        assertEquals("DIFF", previewRemove.status());
        assertEquals(1, previewRemove.version());
        assertTrue(previewRemove.diff().stream().anyMatch(d -> d.change().equals("REMOVED")));

        BindingSyncResult applyRemove = IdentityContract.validateBindingSync(productA, entries, policies,
                new BindingSyncRequest("A", "test", "c-webA", List.of(PoolId.of("P")),
                        List.of(), BindingMode.APPLY, 1));
        assertEquals("CHANGED", applyRemove.status());
        assertEquals(2, applyRemove.version());
        assertTrue(applyRemove.applied());

        assertCode(ErrorCode.VERSION_CONFLICT, () -> IdentityContract.validateBindingSync(productA, entries, policies,
                new BindingSyncRequest("A", "test", "c-webA", List.of(PoolId.of("P")),
                        List.of(), BindingMode.PREVIEW, 0)));
        assertCode(ErrorCode.POOL_BINDING_ESCALATION, () -> IdentityContract.validateBindingSync(productA, entries, policies,
                new BindingSyncRequest("A", "test", "c-webA", List.of(PoolId.of("P"), PoolId.of("Q")),
                        List.of(PoolId.of("P")), BindingMode.PREVIEW, 1)));
    }

    // ---------- AC02 ----------

    @Test
    void AC02_public_client_secret_forbidden() {
        ClientPolicy bad = new ClientPolicy("webA-public", "c-mobileA", "test", ClientKind.PUBLIC, "A",
                List.of(URI.create("https://m.example.invalid/callback")),
                List.of(URI.create("https://m.example.invalid/logout")),
                "hh-api", Set.of("openid"), Set.of(PoolId.of("P")),
                Set.of(GrantType.AUTHORIZATION_CODE), Set.of(PkceMethod.S256),
                true, "vault://iam/leak", true, session(), 1);
        assertCode(ErrorCode.PUBLIC_CLIENT_SECRET_FORBIDDEN,
                () -> IdentityContract.validateClientPolicy(bad, List.of(entryAPublic())));
    }

    @Test
    void AC02_public_client_credentials_forbidden() {
        ClientPolicy bad = new ClientPolicy("webA-public", "c-mobileA", "test", ClientKind.PUBLIC, "A",
                List.of(URI.create("https://m.example.invalid/callback")),
                List.of(URI.create("https://m.example.invalid/logout")),
                "hh-api", Set.of("openid"), Set.of(PoolId.of("P")),
                Set.of(GrantType.CLIENT_CREDENTIALS), Set.of(),
                false, null, true, session(), 1);
        assertCode(ErrorCode.PUBLIC_CLIENT_CREDENTIALS_FORBIDDEN,
                () -> IdentityContract.validateClientPolicy(bad, List.of(entryAPublic())));
    }

    @Test
    void AC02_implicit_and_password_grants_forbidden() {
        for (GrantType forbidden : List.of(GrantType.IMPLICIT, GrantType.PASSWORD)) {
            ClientPolicy bad = new ClientPolicy("webA", "c-webA", "test", ClientKind.BFF, "A",
                    List.of(URI.create("https://a.example.invalid/callbacks")),
                    List.of(URI.create("https://a.example.invalid/logout")),
                    "hh-api", Set.of("openid"), Set.of(PoolId.of("P")),
                    Set.of(GrantType.AUTHORIZATION_CODE, forbidden), Set.of(PkceMethod.S256),
                    true, "vault://iam/c-webA", true, session(), 1);
            assertCode(forbidden == GrantType.IMPLICIT ? ErrorCode.IMPLICIT_GRANT_FORBIDDEN
                    : ErrorCode.PASSWORD_GRANT_FORBIDDEN,
                    () -> IdentityContract.validateClientPolicy(bad, List.of(entryA())));
        }
    }

    @Test
    void AC02_pkce_required_and_plain_or_none_rejected() {
        for (Set<PkceMethod> methods : List.<Set<PkceMethod>>of(Set.of(), Set.of(PkceMethod.PLAIN), Set.of(PkceMethod.NONE))) {
            ClientPolicy bad = new ClientPolicy("webA", "c-webA", "test", ClientKind.BFF, "A",
                    List.of(URI.create("https://a.example.invalid/callbacks")),
                    List.of(URI.create("https://a.example.invalid/logout")),
                    "hh-api", Set.of("openid", "profile"), Set.of(PoolId.of("P")),
                    Set.of(GrantType.AUTHORIZATION_CODE), methods,
                    true, "vault://iam/c-webA", true, session(), 1);
            ErrorCode expected = methods.contains(PkceMethod.PLAIN) ? ErrorCode.PKCE_PLAIN_FORBIDDEN
                    : methods.contains(PkceMethod.NONE) ? ErrorCode.PKCE_NONE_FORBIDDEN : ErrorCode.PKCE_REQUIRED;
            assertCode(expected, () -> IdentityContract.validateClientPolicy(bad, List.of(entryA())));
        }
        IdentityContract.validateClientPolicy(bffA(), List.of(entryA()));
    }

    @Test
    void AC02_callbacks_exact_https_and_wildcard_or_dev_rejected() {
        ClientPolicy wildcard = bff("webA", "A", "c-webA", "test", "https://a.example.invalid/*",
                "https://a.example.invalid/logout", Set.of(PoolId.of("P")), 1);
        assertCode(ErrorCode.CALLBACK_WILDCARD_FORBIDDEN,
                () -> IdentityContract.validateClientPolicy(wildcard, List.of(entryA())));
        ClientPolicy insecure = bff("webA", "A", "c-webA", "test", "http://a.example.invalid/callbacks",
                "https://a.example.invalid/logout", Set.of(PoolId.of("P")), 1);
        assertCode(ErrorCode.INVALID_CALLBACK,
                () -> IdentityContract.validateClientPolicy(insecure, List.of(entryA())));
        EntryRegistration local = localDevEntry("webA-local", "A");
        ClientPolicy localPolicy = bff("webA-local", "A", "c-local", "local-dev",
                "http://localhost:3000/callback", "http://localhost:3000/logout", Set.of(PoolId.of("P")), 1);
        IdentityContract.validateClientPolicy(localPolicy, List.of(local));
        assertCode(ErrorCode.LOCAL_DEV_EXCEPTION_INVALID, () -> new EntryRegistration("bad", "test", "A",
                URI.create("http://localhost:3000"), LoginMode.DEFAULT, true));
    }

    @Test
    void AC02_callbacks_and_logout_exact_environment_and_ownership() {
        ClientPolicy wrongOwner = bff("webA", "A", "c-webA", "test", "https://other.example.invalid/callbacks",
                "https://a.example.invalid/logout", Set.of(PoolId.of("P")), 1);
        assertCode(ErrorCode.CALLBACK_OWNERSHIP_MISMATCH,
                () -> IdentityContract.validateClientPolicy(wrongOwner, List.of(entryA())));

        List<EntryRegistration> entries = List.of(entryA());
        List<ClientPolicy> policies = List.of(bffA());
        assertEquals("https://a.example.invalid/callbacks",
                IdentityContract.resolveRegisteredCallback(entries, policies, "webA", "test", "c-webA",
                        CallbackKind.LOGIN, "https://a.example.invalid/callbacks"));
        assertCode(ErrorCode.CALLBACK_NOT_REGISTERED, () -> IdentityContract.resolveRegisteredCallback(
                entries, policies, "webA", "test", "c-webA", CallbackKind.LOGIN,
                "https://a.example.invalid/not-registered"));
        assertCode(ErrorCode.CALLBACK_OWNERSHIP_MISMATCH, () -> IdentityContract.resolveRegisteredCallback(
                entries, policies, "webA", "test", "c-webA", CallbackKind.LOGOUT,
                "https://a.example.invalid/callbacks"));
        assertCode(ErrorCode.CLIENT_NOT_REGISTERED, () -> IdentityContract.resolveRegisteredCallback(
                entries, policies, "webA", "prod", "c-webA", CallbackKind.LOGIN,
                "https://a.example.invalid/callbacks"));
    }

    @Test
    void AC02_service_client_only_client_credentials() {
        EntryRegistration svcEntry = entry("svcA", "test", "A", "https://svc.example.invalid");
        IdentityContract.validateClientPolicy(serviceClient("svcA", "A", "svcA", "test"), List.of(svcEntry));

        ClientPolicy authCode = new ClientPolicy("svcA", "svcA", "test", ClientKind.SERVICE, "A",
                List.of(), List.of(), "hh-api", Set.of("orders.read"), Set.of(),
                Set.of(GrantType.AUTHORIZATION_CODE), Set.of(PkceMethod.S256),
                true, "vault://iam/svcA", false, session(), 1);
        assertCode(ErrorCode.GRANT_FORBIDDEN,
                () -> IdentityContract.validateClientPolicy(authCode, List.of(svcEntry)));

        ClientPolicy withCallback = new ClientPolicy("svcA", "svcA", "test", ClientKind.SERVICE, "A",
                List.of(URI.create("https://svc.example.invalid/cb")), List.of(),
                "hh-api", Set.of("orders.read"), Set.of(),
                Set.of(GrantType.CLIENT_CREDENTIALS), Set.of(),
                true, "vault://iam/svcA", false, session(), 1);
        assertCode(ErrorCode.CALLBACK_OWNERSHIP_MISMATCH,
                () -> IdentityContract.validateClientPolicy(withCallback, List.of(svcEntry)));

        ClientPolicy withPkce = new ClientPolicy("svcA", "svcA", "test", ClientKind.SERVICE, "A",
                List.of(), List.of(), "hh-api", Set.of("orders.read"), Set.of(),
                Set.of(GrantType.CLIENT_CREDENTIALS), Set.of(PkceMethod.S256),
                true, "vault://iam/svcA", false, session(), 1);
        assertCode(ErrorCode.PKCE_NOT_APPLICABLE,
                () -> IdentityContract.validateClientPolicy(withPkce, List.of(svcEntry)));

        ClientPolicy delegatingService = new ClientPolicy("svcA", "svcA", "test", ClientKind.SERVICE, "A",
                List.of(), List.of(), "hh-api", Set.of("orders.read"), Set.of(),
                Set.of(GrantType.CLIENT_CREDENTIALS), Set.of(),
                true, "vault://iam/svcA", true, session(), 1);
        assertCode(ErrorCode.SERVICE_AS_USER_REJECTED,
                () -> IdentityContract.validateClientPolicy(delegatingService, List.of(svcEntry)));
    }

    @Test
    void AC02_secret_ref_and_session_policy_validated() {
        ClientPolicy rawSecret = new ClientPolicy("webA", "c-webA", "test", ClientKind.BFF, "A",
                List.of(URI.create("https://a.example.invalid/callbacks")),
                List.of(URI.create("https://a.example.invalid/logout")),
                "hh-api", Set.of("openid"), Set.of(PoolId.of("P")),
                Set.of(GrantType.AUTHORIZATION_CODE), Set.of(PkceMethod.S256),
                true, "plain-secret-123", true, session(), 1);
        assertCode(ErrorCode.INVALID_SECRET_REF,
                () -> IdentityContract.validateClientPolicy(rawSecret, List.of(entryA())));

        ClientPolicy noSecret = new ClientPolicy("webA", "c-webA", "test", ClientKind.BFF, "A",
                List.of(URI.create("https://a.example.invalid/callbacks")),
                List.of(URI.create("https://a.example.invalid/logout")),
                "hh-api", Set.of("openid"), Set.of(PoolId.of("P")),
                Set.of(GrantType.AUTHORIZATION_CODE), Set.of(PkceMethod.S256),
                false, null, true, session(), 1);
        assertCode(ErrorCode.SECRET_REF_REQUIRED,
                () -> IdentityContract.validateClientPolicy(noSecret, List.of(entryA())));

        assertCode(ErrorCode.INVALID_SESSION_POLICY,
                () -> new SessionPolicy(600, 300, 900, 86400, 1800, 3600, 3600, 60));
        assertCode(ErrorCode.INVALID_SESSION_POLICY,
                () -> new SessionPolicy(300, 600, 900, 86400, 1800, 3600, 3600, 999));
    }

    @Test
    void AC02_provider_port_five_actions_and_typed_failures() {
        Set<String> names = new java.util.TreeSet<>();
        for (Method method : ProviderPort.class.getDeclaredMethods()) {
            names.add(method.getName());
        }
        assertEquals(Set.of("create", "read", "diff", "disable", "reconcile"), names);
        for (ProviderFailureClass failure : List.of(ProviderFailureClass.INVALID_REQUEST,
                ProviderFailureClass.NOT_FOUND, ProviderFailureClass.CONFLICT, ProviderFailureClass.DENIED,
                ProviderFailureClass.UNSUPPORTED, ProviderFailureClass.DRIFT_DETECTED,
                ProviderFailureClass.REMOTE_UNAVAILABLE, ProviderFailureClass.PARTIAL_FAILURE,
                ProviderFailureClass.UNKNOWN_RESULT, ProviderFailureClass.IDEMPOTENCY_CONFLICT,
                ProviderFailureClass.DISABLE_REFUSED)) {
            ProviderException ex = new ProviderException(failure, "CODE", failure == ProviderFailureClass.REMOTE_UNAVAILABLE, "req-1");
            assertEquals(failure, ex.failureClass());
            assertEquals(failure == ProviderFailureClass.REMOTE_UNAVAILABLE, ex.retryable());
            assertEquals("req-1", ex.requestId());
        }
    }

    @Test
    void AC02_field_ownership_and_admin_commands_separated() {
        var ownership = IdentityContract.fieldOwnership();
        assertEquals(IdentityContract.FieldOwner.APP_IDENTITY_CENTER, ownership.get("app.*"));
        assertEquals(IdentityContract.FieldOwner.APP_IDENTITY_CENTER, ownership.get("client.desired.*"));
        assertEquals(IdentityContract.FieldOwner.IAM_AUTH_MODULE, ownership.get("client.actual.*"));
        assertEquals(IdentityContract.FieldOwner.IAM_AUTH_MODULE, ownership.get("signing_key.*"));
        assertEquals(IdentityContract.FieldOwner.ORG_PERMISSION_CENTER, ownership.get("tenant.*"));
        assertEquals(IdentityContract.FieldOwner.ENTRY_BFF, ownership.get("bff.session.*"));
        assertTrue(ownership.containsKey("pool.mapping.issuer"));
        assertTrue(ownership.containsKey("pool.mapping.stable_external_id"));
        assertTrue(ownership.containsKey("pool.mapping.trust_policy"));
        var commands = IdentityContract.accountCommands();
        assertEquals("v1", commands.get("account.create").version());
        assertTrue(commands.get("account.unlink_login").idempotent() == false);
        assertTrue(commands.get("session.revoke_all").idempotent());
        assertTrue(IdentityContract.loginModes().get("THEME").trusted_form());
        assertFalse(IdentityContract.loginModes().get("CUSTOM").executable_script_allowed());
    }

    // ---------- AC03 ----------

    @Test
    void AC03_same_email_different_identity_not_auto_merged() {
        PoolDefinition poolP = pool("P");
        Issuer issuer = Issuer.of(ISSUER_P);
        IdentityResolution first = IdentityContract.resolveExternalIdentity(poolP, issuer, "sub-a",
                "same@example.invalid", "+8613800000000", List.of());
        assertTrue(first.created());
        IdentityResolution second = IdentityContract.resolveExternalIdentity(poolP, issuer, "sub-b",
                "same@example.invalid", "+8613800000000", List.of(first.identity()));
        assertTrue(second.created());
        assertNotEquals(first.subject().user_id(), second.subject().user_id());
        assertNotEquals(first.subject(), second.subject());
        IdentityResolution repeat = IdentityContract.resolveExternalIdentity(poolP, issuer, "sub-a",
                "same@example.invalid", "+8613800000000", List.of(first.identity(), second.identity()));
        assertFalse(repeat.created());
        assertEquals(first.subject(), repeat.subject());
    }

    @Test
    void AC03_contact_merge_forbidden_and_phone_not_merge_key() {
        assertCode(ErrorCode.AUTO_MERGE_FORBIDDEN,
                () -> new TrustPolicy("tp", Set.of(ISSUER_P), true));
        PoolDefinition poolP = pool("P");
        Issuer issuer = Issuer.of(ISSUER_P);
        ExternalIdentity first = IdentityContract.resolveExternalIdentity(poolP, issuer, "sub-1",
                null, "+8613800000000", List.of()).identity();
        IdentityResolution second = IdentityContract.resolveExternalIdentity(poolP, issuer, "sub-2",
                null, "+8613800000000", List.of(first));
        assertTrue(second.created());
        assertNotEquals(first.user_id(), second.identity().user_id());
    }

    @Test
    void AC03_duplicate_entry_and_duplicate_callbacks_rejected() {
        List<EntryRegistration> duplicateEntries = List.of(entryA(),
                new EntryRegistration("webA", "prod", "A", URI.create("https://a.example.invalid"),
                        LoginMode.DEFAULT, false));
        assertCode(ErrorCode.ENTRY_DUPLICATE, () -> IdentityContract.validateClientRegistry(duplicateEntries, List.of()));

        EntryRegistration secondSameOrigin = entry("webA2", "test", "A", "https://a.example.invalid");
        ClientPolicy duplicateCallback = bff("webA2", "A", "c-webA2", "test",
                "https://a.example.invalid/callbacks", "https://a.example.invalid/logout2",
                Set.of(PoolId.of("P")), 1);
        assertCode(ErrorCode.CALLBACK_DUPLICATE, () -> IdentityContract.validateClientRegistry(
                List.of(entryA(), secondSameOrigin), List.of(bffA(), duplicateCallback)));

        ClientPolicy duplicateLogout = bff("webA2", "A", "c-webA2", "test",
                "https://a.example.invalid/callbacks2", "https://a.example.invalid/logout",
                Set.of(PoolId.of("P")), 1);
        assertCode(ErrorCode.LOGOUT_URI_DUPLICATE, () -> IdentityContract.validateClientRegistry(
                List.of(entryA(), secondSameOrigin), List.of(bffA(), duplicateLogout)));
    }

    @Test
    void AC03_wrong_ownership_and_unregistered_callback_rejected() {
        ClientPolicy wrong = bff("webA", "A", "c-webA", "test", "https://b.example.invalid/callbacks",
                "https://a.example.invalid/logout", Set.of(PoolId.of("P")), 1);
        assertCode(ErrorCode.CALLBACK_OWNERSHIP_MISMATCH,
                () -> IdentityContract.validateClientPolicy(wrong, List.of(entryA())));
        List<EntryRegistration> entries = List.of(entryA());
        List<ClientPolicy> policies = List.of(bffA());
        assertCode(ErrorCode.CALLBACK_NOT_REGISTERED, () -> IdentityContract.resolveRegisteredCallback(
                entries, policies, "webA", "test", "c-webA", CallbackKind.LOGIN,
                "https://a.example.invalid/unregistered"));
        assertCode(ErrorCode.CLIENT_NOT_REGISTERED, () -> IdentityContract.resolveRegisteredCallback(
                entries, policies, "webA", "test", "c-unknown", CallbackKind.LOGIN,
                "https://a.example.invalid/callbacks"));
        assertEquals("https://a.example.invalid/logout",
                IdentityContract.resolveRegisteredCallback(entries, policies, "webA", "test", "c-webA",
                        CallbackKind.LOGOUT, "https://a.example.invalid/logout"));
    }

    @Test
    void AC03_tenant_does_not_auto_create_pool_and_issuer_isolated() {
        List<EntryRegistration> entries = List.of(entryA());
        List<ClientPolicy> policies = List.of(bffA());
        ProductRegistration productA = product("A", Set.of(PoolId.of("P")));
        assertCode(ErrorCode.POOL_BINDING_ESCALATION, () -> IdentityContract.validateBindingSync(
                productA, entries, policies,
                new BindingSyncRequest("A", "test", "c-webA", List.of(PoolId.of("P"), PoolId.of("Q")),
                        List.of(PoolId.of("P")), BindingMode.PREVIEW, 1)));
        assertCode(ErrorCode.ISSUER_MISMATCH, () -> IdentityContract.mapPoolSubject(
                pool("P"), Issuer.of(ISSUER_Q), "sub-1"));
        PoolDefinition poolQ = poolQ();
        assertEquals("Q", IdentityContract.mapPoolSubject(poolQ, Issuer.of(ISSUER_Q), "sub-1").pool_id());
        assertNotEquals(IdentityContract.mapPoolSubject(pool("P"), Issuer.of(ISSUER_P), "sub-1"),
                IdentityContract.mapPoolSubject(poolQ, Issuer.of(ISSUER_Q), "sub-1"));
    }

    @Test
    void AC03_duplicate_client_and_policy_rejected() {
        List<EntryRegistration> entries = List.of(entryA(), entryAPublic());
        ClientPolicy duplicateClient = bff("webA-public", "A", "c-webA", "test",
                "https://m.example.invalid/callbacks", "https://m.example.invalid/logout",
                Set.of(PoolId.of("P")), 1);
        assertCode(ErrorCode.CLIENT_DUPLICATE,
                () -> IdentityContract.validateClientRegistry(entries, List.of(bffA(), duplicateClient)));

        ClientPolicy dupPolicy1 = bffA();
        ClientPolicy dupPolicy2 = bff("webA", "A", "c-other", "test",
                "https://a.example.invalid/callbacks2", "https://a.example.invalid/logout2",
                Set.of(PoolId.of("P")), 1);
        assertCode(ErrorCode.DUPLICATE_CLIENT_POLICY,
                () -> IdentityContract.resolveClientPolicy("webA", "test", List.of(dupPolicy1, dupPolicy2)));
    }

    @Test
    void AC03_invalid_issuer_and_scope_rejected() {
        assertCode(ErrorCode.INVALID_ISSUER, () -> Issuer.of("http://id.example.invalid/P"));
        assertCode(ErrorCode.INVALID_ISSUER, () -> Issuer.of("https://user@id.example.invalid/P"));
        assertCode(ErrorCode.INVALID_ISSUER, () -> Issuer.of("https://id.example.invalid/P?x=1"));
        assertCode(ErrorCode.INVALID_INPUT, () -> new ClientPolicy("webA", "c-webA", "test", ClientKind.BFF, "A",
                List.of(URI.create("https://a.example.invalid/callbacks")),
                List.of(URI.create("https://a.example.invalid/logout")),
                "hh-api", Set.of("*"), Set.of(PoolId.of("P")),
                Set.of(GrantType.AUTHORIZATION_CODE), Set.of(PkceMethod.S256),
                true, "vault://iam/c-webA", true, session(), 1));
        assertCode(ErrorCode.ENTRY_DUPLICATE, () -> IdentityContract.validateClientRegistry(
                List.of(entryA(), new EntryRegistration("webA", "prod", "A",
                        URI.create("https://prod.example.invalid"), LoginMode.DEFAULT, false)), List.of()));
    }
}
