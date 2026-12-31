package hh.contracts.api;

import hh.security.api.PrincipalKind;
import hh.security.api.TrustedContext;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * P01 产品与身份契约：只发布值类型、纯校验规则、映射函数和端口接口。
 *
 * <p>本卡不写数据库、不落迁移、不发起外部网络调用；所有拒绝都在返回新对象前完成。</p>
 */
public final class IdentityContract {

    private IdentityContract() {
    }

    /** 契约版本，与 identity.openapi.json 的 x-hh-contract-version 保持一致。 */
    public static final String CONTRACT_VERSION = "1.0.0";
    /** 认证审计事件信封版本，供后续 H 实现卡沿用。 */
    public static final String AUTH_AUDIT_EVENT_VERSION = "1.0";

    private static final Pattern ID = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$");
    private static final Pattern USER_ID = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$");
    private static final Pattern SECRET_REF = Pattern.compile("^(vault|secret|env)://[A-Za-z0-9._/-]{1,200}$");
    private static final Pattern AUDIENCE = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$");
    private static final Pattern SCOPE = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$");
    private static final Pattern AUTHORITY_HOST = Pattern.compile("^[A-Za-z0-9.-]+$");

    /** 有类型拒绝码；调用方可按枚举精确分支，不依赖异常文本。 */
    public enum ErrorCode {
        INVALID_INPUT,
        INVALID_ISSUER,
        INVALID_SUBJECT,
        INVALID_POOL,
        INVALID_ENTRY,
        INVALID_ORIGIN,
        INVALID_CALLBACK,
        INVALID_SESSION_POLICY,
        INVALID_SECRET_REF,
        CALLBACK_WILDCARD_FORBIDDEN,
        LOCAL_DEV_EXCEPTION_INVALID,
        ENTRY_DUPLICATE,
        ENTRY_NOT_REGISTERED,
        ENTRY_OWNERSHIP_MISMATCH,
        CLIENT_DUPLICATE,
        CLIENT_NOT_REGISTERED,
        DUPLICATE_CLIENT_POLICY,
        CALLBACK_DUPLICATE,
        LOGOUT_URI_DUPLICATE,
        CALLBACK_OWNERSHIP_MISMATCH,
        CALLBACK_NOT_REGISTERED,
        GRANT_FORBIDDEN,
        IMPLICIT_GRANT_FORBIDDEN,
        PASSWORD_GRANT_FORBIDDEN,
        PUBLIC_CLIENT_SECRET_FORBIDDEN,
        PUBLIC_CLIENT_CREDENTIALS_FORBIDDEN,
        SERVICE_POOL_FORBIDDEN,
        SERVICE_AS_USER_REJECTED,
        SECRET_REF_REQUIRED,
        SECRET_REF_FORBIDDEN,
        PKCE_REQUIRED,
        PKCE_PLAIN_FORBIDDEN,
        PKCE_NONE_FORBIDDEN,
        PKCE_NOT_APPLICABLE,
        SCOPE_ESCALATION,
        AUTO_MERGE_FORBIDDEN,
        UNTRUSTED_ISSUER,
        ISSUER_MISMATCH,
        POOL_DISABLED,
        MEMBERSHIP_NOT_FOUND,
        MEMBER_ID_REUSED_ACROSS_TENANTS,
        INVALID_TENANT_SWITCH,
        CONTEXT_EXPIRED,
        CONTEXT_SUBJECT_MISMATCH,
        APP_OWNERSHIP_MISMATCH,
        POOL_BINDING_ESCALATION,
        VERSION_CONFLICT,
        DUPLICATE_LIST_ITEM,
        INVALID_MODE
    }

    /** 契约层拒绝异常，携带稳定错误码。 */
    public static final class ContractException extends RuntimeException {
        private final ErrorCode code;

        public ContractException(ErrorCode code, String message) {
            super(code + ": " + message);
            this.code = Objects.requireNonNull(code, "code");
        }

        public ErrorCode code() {
            return code;
        }
    }

    private static ContractException fail(ErrorCode code, String message) {
        return new ContractException(code, message);
    }

    private static String requireText(String value, ErrorCode code, String field) {
        if (value == null || value.isBlank()) {
            throw fail(code, field + " is required");
        }
        return value.trim();
    }

    private static String requireId(String value, ErrorCode code, String field) {
        String text = requireText(value, code, field);
        if (!ID.matcher(text).matches()) {
            throw fail(code, field + " has invalid format");
        }
        return text;
    }

    private static boolean hasText(String value) {
        return value != null && !value.isBlank();
    }

    private static String nullableText(String value) {
        return hasText(value) ? value.trim() : null;
    }

    /** 池/签发方值对象；issuer 必须是精确 HTTPS 地址，去掉尾斜杠后比较。 */
    public record Issuer(String value) {
        public Issuer {
            String raw = requireText(value, ErrorCode.INVALID_ISSUER, "issuer");
            URI uri;
            try {
                uri = URI.create(raw);
            } catch (IllegalArgumentException e) {
                throw fail(ErrorCode.INVALID_ISSUER, "issuer must be an absolute https URI");
            }
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null
                    || uri.getRawUserInfo() != null || uri.getRawQuery() != null
                    || uri.getRawFragment() != null || !AUTHORITY_HOST.matcher(uri.getHost()).matches()) {
                throw fail(ErrorCode.INVALID_ISSUER, "issuer must be an https URI without query, fragment or userinfo");
            }
            String normalized = raw;
            while (normalized.endsWith("/") && normalized.length() > "https://".length() + 1) {
                normalized = normalized.substring(0, normalized.length() - 1);
            }
            value = normalized;
        }

        public static Issuer of(String raw) {
            return new Issuer(raw);
        }

        @Override
        public String toString() {
            return value;
        }
    }

    /** 用户池标识。 */
    public record PoolId(String value) {
        public PoolId {
            value = requireId(value, ErrorCode.INVALID_POOL, "poolId");
        }

        public static PoolId of(String raw) {
            return new PoolId(raw);
        }

        @Override
        public String toString() {
            return value;
        }
    }

    /** 池内主体：只用 pool_id + user_id 定位，不携带或比较联系方式。 */
    public record PoolSubject(String pool_id, String user_id) {
        public PoolSubject {
            pool_id = requireId(pool_id, ErrorCode.INVALID_POOL, "pool_id");
            String uid = requireText(user_id, ErrorCode.INVALID_SUBJECT, "user_id");
            if (!USER_ID.matcher(uid).matches()) {
                throw fail(ErrorCode.INVALID_SUBJECT, "user_id has invalid format");
            }
            user_id = uid;
        }

        public PoolId pool() {
            return PoolId.of(pool_id);
        }
    }

    /** 池信任策略；明示禁止按联系方式自动合并，构建时即拒绝 allowContactMerge=true。 */
    public record TrustPolicy(String policy_id, Set<String> allowed_issuers, boolean allow_contact_merge) {
        public TrustPolicy {
            policy_id = requireId(policy_id, ErrorCode.INVALID_INPUT, "policy_id");
            if (allow_contact_merge) {
                throw fail(ErrorCode.AUTO_MERGE_FORBIDDEN, "contact based automatic merge is forbidden");
            }
            if (allowed_issuers == null || allowed_issuers.isEmpty()) {
                throw fail(ErrorCode.INVALID_INPUT, "allowed_issuers must not be empty");
            }
            Set<String> normalized = new LinkedHashSet<>();
            for (String issuer : allowed_issuers) {
                normalized.add(Issuer.of(issuer).value());
            }
            allowed_issuers = Collections.unmodifiableSet(normalized);
        }

        public boolean allows(Issuer issuer) {
            return issuer != null && allowed_issuers.contains(issuer.value());
        }
    }

    /** 池定义：池与可信 issuer 一一绑定。 */
    public record PoolDefinition(PoolId pool_id, Issuer issuer, TrustPolicy trust_policy, boolean active) {
        public PoolDefinition {
            Objects.requireNonNull(pool_id, "pool_id");
            Objects.requireNonNull(issuer, "issuer");
            Objects.requireNonNull(trust_policy, "trust_policy");
            if (!trust_policy.allows(issuer)) {
                throw fail(ErrorCode.UNTRUSTED_ISSUER, "pool issuer is not allowed by its trust policy");
            }
        }

        public static PoolDefinition of(String poolId, String issuer, TrustPolicy trustPolicy, boolean active) {
            return new PoolDefinition(PoolId.of(poolId), Issuer.of(issuer), trustPolicy, active);
        }
    }

    /** 外部身份只按 (pool_id, issuer, sub) 匹配；email/phone 仅为展示元数据，不参与合并键。 */
    public record ExternalIdentity(
            String pool_id,
            String issuer,
            String sub,
            String user_id,
            String email,
            String phone,
            String trust_policy_id) {
        public ExternalIdentity {
            pool_id = requireId(pool_id, ErrorCode.INVALID_POOL, "pool_id");
            issuer = Issuer.of(issuer).value();
            sub = requireText(sub, ErrorCode.INVALID_SUBJECT, "sub");
            if (sub.length() > 2048) {
                throw fail(ErrorCode.INVALID_SUBJECT, "sub is too long");
            }
            String uid = requireText(user_id, ErrorCode.INVALID_SUBJECT, "user_id");
            if (!USER_ID.matcher(uid).matches()) {
                throw fail(ErrorCode.INVALID_SUBJECT, "user_id has invalid format");
            }
            user_id = uid;
            email = nullableText(email);
            phone = nullableText(phone);
            trust_policy_id = requireId(trust_policy_id, ErrorCode.INVALID_INPUT, "trust_policy_id");
        }

        public boolean sameExternalKey(String poolId, String issuerValue, String subject) {
            return pool_id.equals(poolId) && issuer.equals(issuerValue) && sub.equals(subject);
        }
    }

    /** 外部身份解析结果；created=true 表示新建池内主体，不因同邮箱/同手机号复用其他主体。 */
    public record IdentityResolution(ExternalIdentity identity, boolean created, PoolSubject subject) {
    }

    /** 外部身份映射：只使用 issuer + sub 与池信任策略，联系方式绝不作为自动合并依据。 */
    public static IdentityResolution resolveExternalIdentity(
            PoolDefinition pool,
            Issuer issuer,
            String sub,
            String email,
            String phone,
            List<ExternalIdentity> existing) {
        Objects.requireNonNull(pool, "pool");
        Objects.requireNonNull(issuer, "issuer");
        String normalizedSub = requireText(sub, ErrorCode.INVALID_SUBJECT, "sub");
        if (!pool.active()) {
            throw fail(ErrorCode.POOL_DISABLED, "pool is not active");
        }
        if (!pool.issuer().equals(issuer)) {
            throw fail(ErrorCode.ISSUER_MISMATCH, "issuer does not match pool");
        }
        if (!pool.trust_policy().allows(issuer)) {
            throw fail(ErrorCode.UNTRUSTED_ISSUER, "issuer is not trusted by pool");
        }
        if (existing != null) {
            for (ExternalIdentity current : existing) {
                if (current != null && current.sameExternalKey(pool.pool_id().value(), issuer.value(), normalizedSub)) {
                    return new IdentityResolution(current, false, new PoolSubject(current.pool_id(), current.user_id()));
                }
            }
        }
        String userId = stableUserId(pool.pool_id().value(), issuer.value(), normalizedSub);
        ExternalIdentity created = new ExternalIdentity(
                pool.pool_id().value(), issuer.value(), normalizedSub, userId,
                nullableText(email), nullableText(phone), pool.trust_policy().policy_id());
        return new IdentityResolution(created, true, new PoolSubject(created.pool_id(), created.user_id()));
    }

    /** issuer + sub → PoolSubject；同一池内同一 issuer+sub 稳定得到同一池内主体。 */
    public static PoolSubject mapPoolSubject(PoolDefinition pool, Issuer issuer, String sub) {
        return resolveExternalIdentity(pool, issuer, sub, null, null, List.of()).subject();
    }

    private static String stableUserId(String poolId, String issuerValue, String sub) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest((poolId + "\n" + issuerValue + "\n" + sub).getBytes(StandardCharsets.UTF_8));
            StringBuilder out = new StringBuilder("u-");
            for (int i = 0; i < 12; i++) {
                out.append(String.format("%02x", hash[i]));
            }
            return out.toString();
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    public enum ClientKind {
        BFF,
        PUBLIC,
        SERVICE
    }

    public enum GrantType {
        AUTHORIZATION_CODE,
        CLIENT_CREDENTIALS,
        IMPLICIT,
        PASSWORD
    }

    public enum PkceMethod {
        S256,
        PLAIN,
        NONE
    }

    public enum LoginMode {
        DEFAULT,
        THEME,
        CUSTOM
    }

    public enum CallbackKind {
        LOGIN,
        LOGOUT
    }

    public enum FieldOwner {
        APP_IDENTITY_CENTER,
        IAM_AUTH_MODULE,
        ORG_PERMISSION_CENTER,
        ENTRY_BFF
    }

    /** 单环境入口登记：entry + env 才能解析 ClientPolicy；回调必须归属于登记 origin。 */
    public record EntryRegistration(
            String entry_id,
            String env,
            String app_id,
            URI origin,
            LoginMode login_mode,
            boolean local_dev_exception_registered) {
        public EntryRegistration {
            entry_id = requireId(entry_id, ErrorCode.INVALID_ENTRY, "entry_id");
            env = requireId(env, ErrorCode.INVALID_ENTRY, "env");
            app_id = requireId(app_id, ErrorCode.INVALID_ENTRY, "app_id");
            Objects.requireNonNull(origin, "origin");
            Objects.requireNonNull(login_mode, "login_mode");
            validateOrigin(origin, env, local_dev_exception_registered);
        }

        public String key() {
            return entry_id + "@" + env;
        }
    }

    private static void validateOrigin(URI origin, String env, boolean localDevRegistered) {
        if (origin == null || origin.getScheme() == null || origin.getHost() == null
                || origin.getRawUserInfo() != null || origin.getRawQuery() != null
                || origin.getRawFragment() != null) {
            throw fail(ErrorCode.INVALID_ORIGIN, "origin must be an absolute origin without userinfo, query or fragment");
        }
        String path = origin.getRawPath();
        if (path != null && !path.isEmpty() && !"/".equals(path)) {
            throw fail(ErrorCode.INVALID_ORIGIN, "origin must not contain a path");
        }
        boolean localHost = isLocalHost(origin.getHost());
        if ("https".equalsIgnoreCase(origin.getScheme())) {
            return;
        }
        if (localDevRegistered && "local-dev".equals(env) && "http".equalsIgnoreCase(origin.getScheme()) && localHost) {
            return;
        }
        if ("http".equalsIgnoreCase(origin.getScheme())) {
            if (localDevRegistered) {
                throw fail(ErrorCode.LOCAL_DEV_EXCEPTION_INVALID,
                        "local dev exception requires env=local-dev and localhost origin");
            }
            throw fail(ErrorCode.INVALID_ORIGIN, "http origin requires a registered local-dev exception");
        }
        throw fail(ErrorCode.INVALID_ORIGIN, "origin must use https");
    }

    private static boolean isLocalHost(String host) {
        return "localhost".equalsIgnoreCase(host) || "127.0.0.1".equals(host) || "::1".equals(host);
    }

    private static int effectivePort(URI uri) {
        if (uri.getPort() != -1) {
            return uri.getPort();
        }
        return "https".equalsIgnoreCase(uri.getScheme()) ? 443 : 80;
    }

    private static boolean sameOrigin(URI origin, URI uri) {
        return origin.getScheme().equalsIgnoreCase(uri.getScheme())
                && origin.getHost().equalsIgnoreCase(uri.getHost())
                && effectivePort(origin) == effectivePort(uri);
    }

    /** 会话与令牌时限策略；所有值必须为正且彼此约束一致。 */
    public record SessionPolicy(
            long authorization_code_ttl_seconds,
            long login_transaction_ttl_seconds,
            long access_token_ttl_seconds,
            long refresh_token_ttl_seconds,
            long idle_timeout_seconds,
            long absolute_timeout_seconds,
            long signing_key_rotation_seconds,
            long clock_skew_seconds) {
        public SessionPolicy {
            if (authorization_code_ttl_seconds < 1 || authorization_code_ttl_seconds > 3600
                    || login_transaction_ttl_seconds < 1 || login_transaction_ttl_seconds > 3600
                    || access_token_ttl_seconds < 1 || refresh_token_ttl_seconds < 1
                    || idle_timeout_seconds < 1 || absolute_timeout_seconds < 1
                    || signing_key_rotation_seconds < 60 || clock_skew_seconds < 0 || clock_skew_seconds > 300) {
                throw fail(ErrorCode.INVALID_SESSION_POLICY, "session policy values are out of range");
            }
            if (access_token_ttl_seconds > absolute_timeout_seconds
                    || refresh_token_ttl_seconds > absolute_timeout_seconds
                    || idle_timeout_seconds > absolute_timeout_seconds
                    || authorization_code_ttl_seconds > login_transaction_ttl_seconds) {
                throw fail(ErrorCode.INVALID_SESSION_POLICY, "session policy TTL ordering is invalid");
            }
        }
    }

    /** 客户端期望策略；secret_ref 只能是秘密引用，禁止明文密钥。 */
    public record ClientPolicy(
            String entry_id,
            String client_id,
            String env,
            ClientKind kind,
            String app_id,
            List<URI> callbacks,
            List<URI> logout_uris,
            String audience,
            Set<String> scopes,
            Set<PoolId> pool_ids,
            Set<GrantType> grants,
            Set<PkceMethod> pkce_methods,
            boolean secret_configured,
            String secret_ref,
            boolean allow_user_delegation,
            SessionPolicy session_policy,
            int version) {
        public ClientPolicy {
            entry_id = requireId(entry_id, ErrorCode.INVALID_INPUT, "entry_id");
            client_id = requireId(client_id, ErrorCode.INVALID_INPUT, "client_id");
            env = requireId(env, ErrorCode.INVALID_INPUT, "env");
            Objects.requireNonNull(kind, "kind");
            app_id = requireId(app_id, ErrorCode.INVALID_INPUT, "app_id");
            callbacks = callbacks == null ? List.of() : List.copyOf(callbacks);
            logout_uris = logout_uris == null ? List.of() : List.copyOf(logout_uris);
            audience = requireText(audience, ErrorCode.INVALID_INPUT, "audience");
            if (!AUDIENCE.matcher(audience).matches()) {
                throw fail(ErrorCode.INVALID_INPUT, "audience has invalid format");
            }
            if (scopes == null || scopes.isEmpty()) {
                throw fail(ErrorCode.INVALID_INPUT, "scopes must not be empty");
            }
            Set<String> normalizedScopes = new LinkedHashSet<>();
            for (String scope : scopes) {
                String s = requireText(scope, ErrorCode.INVALID_INPUT, "scope");
                if ("*".equals(s) || !SCOPE.matcher(s).matches()) {
                    throw fail(ErrorCode.INVALID_INPUT, "scope must be explicit");
                }
                normalizedScopes.add(s);
            }
            scopes = Collections.unmodifiableSet(normalizedScopes);
            pool_ids = pool_ids == null ? Set.of() : Set.copyOf(pool_ids);
            grants = grants == null ? Set.of() : Set.copyOf(grants);
            pkce_methods = pkce_methods == null ? Set.of() : Set.copyOf(pkce_methods);
            secret_ref = nullableText(secret_ref);
            if (secret_configured && secret_ref == null) {
                throw fail(ErrorCode.SECRET_REF_REQUIRED, "secret_ref is required when secret_configured=true");
            }
            Objects.requireNonNull(session_policy, "session_policy");
            if (version < 0) {
                throw fail(ErrorCode.INVALID_INPUT, "version must be >= 0");
            }
        }
    }

    /** 产品登记：应用允许的池集合是客户端池集合的上界。 */
    public record ProductRegistration(String app_id, String name, String owner_id, boolean enabled,
                                      Set<PoolId> pool_ids, int version) {
        public ProductRegistration {
            app_id = requireId(app_id, ErrorCode.INVALID_INPUT, "app_id");
            name = requireText(name, ErrorCode.INVALID_INPUT, "name");
            owner_id = requireId(owner_id, ErrorCode.INVALID_INPUT, "owner_id");
            if (pool_ids == null || pool_ids.isEmpty()) {
                throw fail(ErrorCode.INVALID_INPUT, "product pool_ids must not be empty");
            }
            pool_ids = Set.copyOf(pool_ids);
            if (version < 0) {
                throw fail(ErrorCode.INVALID_INPUT, "version must be >= 0");
            }
        }
    }

    private static void validateEntries(List<EntryRegistration> entries) {
        if (entries == null || entries.isEmpty()) {
            throw fail(ErrorCode.ENTRY_NOT_REGISTERED, "entries must not be empty");
        }
        Set<String> ids = new LinkedHashSet<>();
        for (EntryRegistration entry : entries) {
            Objects.requireNonNull(entry, "entry");
            if (!ids.add(entry.entry_id())) {
                throw fail(ErrorCode.ENTRY_DUPLICATE, "duplicate entry_id: " + entry.entry_id());
            }
        }
    }

    private static void validateCallbackUri(URI uri, EntryRegistration entry, ErrorCode ownershipCode) {
        if (uri == null || uri.getScheme() == null || uri.getHost() == null || uri.isAbsolute() == false) {
            throw fail(ErrorCode.INVALID_CALLBACK, "callback must be an absolute URI");
        }
        String raw = uri.toString();
        if (raw.contains("*")) {
            throw fail(ErrorCode.CALLBACK_WILDCARD_FORBIDDEN, "wildcard callback is forbidden");
        }
        if (uri.getRawUserInfo() != null || uri.getRawQuery() != null || uri.getRawFragment() != null) {
            throw fail(ErrorCode.INVALID_CALLBACK, "callback must be an exact URI without query, fragment or userinfo");
        }
        String path = uri.getRawPath();
        if (path == null || path.isBlank() || "/".equals(path)) {
            throw fail(ErrorCode.INVALID_CALLBACK, "callback must have an exact path");
        }
        boolean https = "https".equalsIgnoreCase(uri.getScheme());
        boolean localHttp = "http".equalsIgnoreCase(uri.getScheme())
                && "local-dev".equals(entry.env())
                && entry.local_dev_exception_registered()
                && isLocalHost(uri.getHost());
        if (!https && !localHttp) {
            throw fail(ErrorCode.INVALID_CALLBACK, "callback must use https unless a registered local-dev exception applies");
        }
        if (!sameOrigin(entry.origin(), uri)) {
            throw fail(ownershipCode, "callback does not belong to registered entry origin");
        }
    }

    private static void validateExactUriList(List<URI> uris, EntryRegistration entry) {
        if (uris == null || uris.isEmpty()) {
            throw fail(ErrorCode.INVALID_CALLBACK, "callbacks/logout_uris must not be empty for user client");
        }
        Set<String> seen = new LinkedHashSet<>();
        for (URI uri : uris) {
            validateCallbackUri(uri, entry, ErrorCode.CALLBACK_OWNERSHIP_MISMATCH);
            if (!seen.add(uri.toString())) {
                throw fail(ErrorCode.CALLBACK_DUPLICATE, "duplicate callback in same client");
            }
        }
    }

    /** 校验单个客户端策略；entry+env 必须匹配已登记入口，规则不含隐式/密码授权或 plain PKCE。 */
    public static ClientPolicy validateClientPolicy(ClientPolicy policy, List<EntryRegistration> entries) {
        Objects.requireNonNull(policy, "policy");
        validateEntries(entries);
        EntryRegistration entry = entries.stream()
                .filter(e -> e.entry_id().equals(policy.entry_id()))
                .findFirst()
                .orElseThrow(() -> fail(ErrorCode.ENTRY_NOT_REGISTERED, "entry_id not registered: " + policy.entry_id()));
        if (!entry.env().equals(policy.env()) || !entry.app_id().equals(policy.app_id())) {
            throw fail(ErrorCode.ENTRY_OWNERSHIP_MISMATCH, "entry env/app_id does not match policy");
        }

        if (policy.grants().contains(GrantType.IMPLICIT)) {
            throw fail(ErrorCode.IMPLICIT_GRANT_FORBIDDEN, "implicit grant is forbidden");
        }
        if (policy.grants().contains(GrantType.PASSWORD)) {
            throw fail(ErrorCode.PASSWORD_GRANT_FORBIDDEN, "resource owner password grant is forbidden");
        }
        if (policy.grants().isEmpty()) {
            throw fail(ErrorCode.GRANT_FORBIDDEN, "at least one grant is required");
        }

        boolean authorizationCode = policy.grants().contains(GrantType.AUTHORIZATION_CODE);
        boolean clientCredentials = policy.grants().contains(GrantType.CLIENT_CREDENTIALS);
        if (authorizationCode) {
            if (policy.pkce_methods().contains(PkceMethod.PLAIN)) {
                throw fail(ErrorCode.PKCE_PLAIN_FORBIDDEN, "pkce plain is forbidden");
            }
            if (policy.pkce_methods().contains(PkceMethod.NONE)) {
                throw fail(ErrorCode.PKCE_NONE_FORBIDDEN, "pkce cannot be disabled");
            }
            if (!policy.pkce_methods().equals(Set.of(PkceMethod.S256))) {
                throw fail(ErrorCode.PKCE_REQUIRED, "authorization_code requires exactly PKCE S256");
            }
        } else if (!policy.pkce_methods().isEmpty()) {
            throw fail(ErrorCode.PKCE_NOT_APPLICABLE, "pkce only applies to authorization_code clients");
        }

        switch (policy.kind()) {
            case PUBLIC -> {
                if (policy.secret_configured() || hasText(policy.secret_ref())) {
                    throw fail(ErrorCode.PUBLIC_CLIENT_SECRET_FORBIDDEN, "public client must not configure a secret");
                }
                if (clientCredentials || !policy.grants().equals(Set.of(GrantType.AUTHORIZATION_CODE))) {
                    throw fail(ErrorCode.PUBLIC_CLIENT_CREDENTIALS_FORBIDDEN,
                            "public client may only use authorization_code");
                }
                if (!policy.allow_user_delegation()) {
                    throw fail(ErrorCode.GRANT_FORBIDDEN, "public client represents a user and requires delegation");
                }
                validateExactUriList(policy.callbacks(), entry);
                validateExactUriList(policy.logout_uris(), entry);
            }
            case BFF -> {
                if (!policy.secret_configured() || policy.secret_ref() == null) {
                    throw fail(ErrorCode.SECRET_REF_REQUIRED, "BFF client requires a confidential secret reference");
                }
                if (!SECRET_REF.matcher(policy.secret_ref()).matches()) {
                    throw fail(ErrorCode.INVALID_SECRET_REF, "secret_ref must be a vault/secret/env reference");
                }
                if (clientCredentials || !policy.grants().equals(Set.of(GrantType.AUTHORIZATION_CODE))) {
                    throw fail(ErrorCode.GRANT_FORBIDDEN, "BFF client may only use authorization_code");
                }
                if (!policy.allow_user_delegation()) {
                    throw fail(ErrorCode.GRANT_FORBIDDEN, "BFF client represents a user and requires delegation");
                }
                validateExactUriList(policy.callbacks(), entry);
                validateExactUriList(policy.logout_uris(), entry);
            }
            case SERVICE -> {
                if (!policy.secret_configured() || policy.secret_ref() == null) {
                    throw fail(ErrorCode.SECRET_REF_REQUIRED, "SERVICE client requires a secret reference");
                }
                if (!SECRET_REF.matcher(policy.secret_ref()).matches()) {
                    throw fail(ErrorCode.INVALID_SECRET_REF, "secret_ref must be a vault/secret/env reference");
                }
                if (authorizationCode || !policy.grants().equals(Set.of(GrantType.CLIENT_CREDENTIALS))) {
                    throw fail(ErrorCode.GRANT_FORBIDDEN, "SERVICE client may only use client_credentials");
                }
                if (!policy.pkce_methods().isEmpty()) {
                    throw fail(ErrorCode.PKCE_NOT_APPLICABLE, "SERVICE client does not use PKCE");
                }
                if (!policy.callbacks().isEmpty() || !policy.logout_uris().isEmpty()) {
                    throw fail(ErrorCode.CALLBACK_OWNERSHIP_MISMATCH, "SERVICE client must not register callbacks");
                }
                if (policy.allow_user_delegation()) {
                    throw fail(ErrorCode.SERVICE_AS_USER_REJECTED, "SERVICE client cannot delegate a user");
                }
                if (!policy.pool_ids().isEmpty()) {
                    throw fail(ErrorCode.SERVICE_POOL_FORBIDDEN, "SERVICE client does not belong to a user pool");
                }
            }
            default -> throw fail(ErrorCode.GRANT_FORBIDDEN, "unsupported client kind");
        }
        return policy;
    }

    /** 校验入口重复、策略归属与跨客户端回调重复。 */
    public static void validateClientRegistry(List<EntryRegistration> entries, List<ClientPolicy> policies) {
        validateEntries(entries);
        if (policies == null) {
            throw fail(ErrorCode.INVALID_INPUT, "policies must not be null");
        }
        Set<String> entryIds = new LinkedHashSet<>();
        Set<String> clientKeys = new LinkedHashSet<>();
        Map<String, String> loginCallbacks = new LinkedHashMap<>();
        Map<String, String> logoutCallbacks = new LinkedHashMap<>();
        for (ClientPolicy policy : policies) {
            validateClientPolicy(policy, entries);
            if (!entryIds.add(policy.entry_id())) {
                throw fail(ErrorCode.ENTRY_DUPLICATE, "duplicate entry_id across policies: " + policy.entry_id());
            }
            String clientKey = policy.app_id() + "|" + policy.env() + "|" + policy.client_id();
            if (!clientKeys.add(clientKey)) {
                throw fail(ErrorCode.CLIENT_DUPLICATE, "duplicate client_id: " + policy.client_id());
            }
            for (URI callback : policy.callbacks()) {
                String raw = callback.toString();
                String key = policy.env() + "|" + raw;
                if (loginCallbacks.containsKey(key)) {
                    throw fail(ErrorCode.CALLBACK_DUPLICATE, "callback already registered: " + raw);
                }
                loginCallbacks.put(key, policy.entry_id());
                if (logoutCallbacks.containsKey(key)) {
                    throw fail(ErrorCode.CALLBACK_DUPLICATE, "callback collides with logout uri: " + raw);
                }
            }
            for (URI logout : policy.logout_uris()) {
                String raw = logout.toString();
                String key = policy.env() + "|" + raw;
                if (logoutCallbacks.containsKey(key)) {
                    throw fail(ErrorCode.LOGOUT_URI_DUPLICATE, "logout uri already registered: " + raw);
                }
                logoutCallbacks.put(key, policy.entry_id());
                if (loginCallbacks.containsKey(key)) {
                    throw fail(ErrorCode.CALLBACK_DUPLICATE, "logout uri collides with callback: " + raw);
                }
            }
        }
    }

    /** 校验产品登记与客户端池子集关系；客户端不能扩大到产品未登记的池。 */
    public static void validateProduct(ProductRegistration product, List<EntryRegistration> entries,
                                       List<ClientPolicy> policies) {
        Objects.requireNonNull(product, "product");
        validateClientRegistry(entries, policies);
        if (policies == null || policies.isEmpty()) {
            throw fail(ErrorCode.CLIENT_NOT_REGISTERED, "product needs at least one client");
        }
        for (ClientPolicy policy : policies) {
            if (!product.app_id().equals(policy.app_id())) {
                throw fail(ErrorCode.APP_OWNERSHIP_MISMATCH, "client app_id does not match product");
            }
            if (!product.pool_ids().containsAll(policy.pool_ids())) {
                throw fail(ErrorCode.POOL_BINDING_ESCALATION,
                        "client pool_ids exceed product allowed pools: " + policy.client_id());
            }
        }
    }

    /** entry + env → ClientPolicy；同一入口/环境必须唯一解析。 */
    public static ClientPolicy resolveClientPolicy(String entryId, String env, List<ClientPolicy> policies) {
        String e = requireId(entryId, ErrorCode.INVALID_ENTRY, "entry_id");
        String v = requireId(env, ErrorCode.INVALID_INPUT, "env");
        if (policies == null) {
            throw fail(ErrorCode.CLIENT_NOT_REGISTERED, "no policies");
        }
        List<ClientPolicy> matched = policies.stream()
                .filter(p -> p.entry_id().equals(e) && p.env().equals(v))
                .toList();
        if (matched.isEmpty()) {
            throw fail(ErrorCode.CLIENT_NOT_REGISTERED, "client policy not registered for entry/env");
        }
        if (matched.size() > 1) {
            throw fail(ErrorCode.DUPLICATE_CLIENT_POLICY, "multiple client policies for entry/env");
        }
        return matched.get(0);
    }

    /** 精确匹配登录或退出回调；重复、通配、错归属或未登记均拒绝。 */
    public static String resolveRegisteredCallback(
            List<EntryRegistration> entries,
            List<ClientPolicy> policies,
            String entryId,
            String env,
            String clientId,
            CallbackKind kind,
            String callback) {
        validateClientRegistry(entries, policies);
        String uriText = requireText(callback, ErrorCode.INVALID_CALLBACK, "callback");
        if (uriText.contains("*")) {
            throw fail(ErrorCode.CALLBACK_WILDCARD_FORBIDDEN, "wildcard callback is forbidden");
        }
        URI target;
        try {
            target = URI.create(uriText);
        } catch (IllegalArgumentException e) {
            throw fail(ErrorCode.INVALID_CALLBACK, "callback is not a valid URI");
        }
        EntryRegistration entry = entries.stream()
                .filter(e -> e.entry_id().equals(entryId) && e.env().equals(env))
                .findFirst()
                .orElseThrow(() -> fail(ErrorCode.CLIENT_NOT_REGISTERED, "entry/env not registered"));
        ClientPolicy policy = policies.stream()
                .filter(p -> p.entry_id().equals(entryId) && p.env().equals(env) && p.client_id().equals(clientId))
                .findFirst()
                .orElseThrow(() -> fail(ErrorCode.CLIENT_NOT_REGISTERED, "client not registered"));
        validateCallbackUri(target, entry, ErrorCode.CALLBACK_OWNERSHIP_MISMATCH);
        List<URI> own = kind == CallbackKind.LOGIN ? policy.callbacks() : policy.logout_uris();
        if (own.stream().anyMatch(u -> u.toString().equals(target.toString()))) {
            return target.toString();
        }
        boolean registeredElsewhere = policies.stream().anyMatch(p -> p.callbacks().stream().anyMatch(u -> u.toString().equals(target.toString()))
                || p.logout_uris().stream().anyMatch(u -> u.toString().equals(target.toString())));
        if (registeredElsewhere) {
            throw fail(ErrorCode.CALLBACK_OWNERSHIP_MISMATCH, "callback belongs to another client");
        }
        throw fail(ErrorCode.CALLBACK_NOT_REGISTERED, "callback is not registered");
    }

    /** 用户委托检查：SERVICE 身份或 SERVICE 客户端不能作为用户；请求 scope 不能越出客户端范围。 */
    public static void validateUserDelegation(ClientPolicy policy, PrincipalKind principalKind,
                                              Set<String> requestedScopes, PoolSubject subject) {
        Objects.requireNonNull(policy, "policy");
        if (principalKind == null || principalKind != PrincipalKind.USER || !policy.allow_user_delegation()
                || policy.kind() == ClientKind.SERVICE) {
            throw fail(ErrorCode.SERVICE_AS_USER_REJECTED, "service identity cannot act as a user");
        }
        if (subject == null || !policy.pool_ids().contains(subject.pool())) {
            throw fail(ErrorCode.POOL_BINDING_ESCALATION, "pool subject not allowed for client");
        }
        if (requestedScopes != null) {
            for (String scope : requestedScopes) {
                if (!policy.scopes().contains(scope)) {
                    throw fail(ErrorCode.SCOPE_ESCALATION, "requested scope exceeds client policy: " + scope);
                }
            }
        }
    }

    /** 租户成员关系：同一池内主体可在多个租户拥有不同的 member_id。 */
    public record TenantMembership(String tenant_id, String member_id, PoolSubject subject, boolean active) {
        public TenantMembership {
            tenant_id = requireId(tenant_id, ErrorCode.INVALID_INPUT, "tenant_id");
            member_id = requireId(member_id, ErrorCode.INVALID_INPUT, "member_id");
            Objects.requireNonNull(subject, "subject");
        }
    }

    public record TenantSwitch(
            String from_tenant_id,
            String from_member_id,
            String to_tenant_id,
            String to_member_id,
            PoolSubject subject) {
    }

    /** 切换两个租户的成员上下文；任一成员无效拒绝，且不同租户必须持有不同成员标识。 */
    public static TenantSwitch switchTenant(List<TenantMembership> memberships, PoolSubject subject,
                                            String fromTenantId, String toTenantId, Instant now) {
        if (subject == null) {
            throw fail(ErrorCode.INVALID_INPUT, "subject is required");
        }
        if (now == null || memberships == null) {
            throw fail(ErrorCode.INVALID_INPUT, "memberships and now are required");
        }
        if (fromTenantId == null || toTenantId == null || fromTenantId.equals(toTenantId)) {
            throw fail(ErrorCode.INVALID_TENANT_SWITCH, "tenant switch requires two distinct tenants");
        }
        TenantMembership from = findActiveMembership(memberships, subject, fromTenantId);
        TenantMembership to = findActiveMembership(memberships, subject, toTenantId);
        if (from.member_id().equals(to.member_id())) {
            throw fail(ErrorCode.MEMBER_ID_REUSED_ACROSS_TENANTS, "member_id must be tenant scoped");
        }
        return new TenantSwitch(from.tenant_id(), from.member_id(), to.tenant_id(), to.member_id(), subject);
    }

    private static TenantMembership findActiveMembership(List<TenantMembership> memberships, PoolSubject subject,
                                                         String tenantId) {
        return memberships.stream()
                .filter(m -> m != null && m.active() && m.tenant_id().equals(tenantId) && m.subject().equals(subject))
                .findFirst()
                .orElseThrow(() -> fail(ErrorCode.MEMBERSHIP_NOT_FOUND, "active membership not found"));
    }

    /** API-011 标签上下文创建所需输入。 */
    public record ContextRequest(String entry_id, String tenant_id, String member_id, String org_id) {
        public ContextRequest {
            entry_id = requireId(entry_id, ErrorCode.INVALID_ENTRY, "entry_id");
            tenant_id = requireId(tenant_id, ErrorCode.INVALID_INPUT, "tenant_id");
            member_id = requireId(member_id, ErrorCode.INVALID_INPUT, "member_id");
            org_id = requireId(org_id, ErrorCode.INVALID_INPUT, "org_id");
        }
    }

    /** API-011 响应样本：字段与 openapi.json 保持一致。 */
    public record ContextResponse(String context_ref, String expires_at, long revision, String app_id, String request_id) {
    }

    /** 由可信上下文生成 API-011 响应；服务身份、过期或主体不匹配均拒绝且不产生上下文。 */
    public static ContextResponse createContextResponse(
            TrustedContext trusted,
            ContextRequest request,
            Instant now,
            PoolDefinition pool,
            List<TenantMembership> memberships,
            EntryRegistration entry,
            ProductRegistration product,
            String newContextRef) {
        if (trusted == null || request == null || now == null || pool == null || memberships == null
                || entry == null || product == null) {
            throw fail(ErrorCode.INVALID_INPUT, "context inputs are required");
        }
        if (!trusted.isUser()) {
            throw fail(ErrorCode.SERVICE_AS_USER_REJECTED, "service identity cannot obtain a user context");
        }
        if (!now.isBefore(trusted.expiresAt())) {
            throw fail(ErrorCode.CONTEXT_EXPIRED, "trusted context has expired");
        }
        if (!trusted.entryId().equals(request.entry_id())
                || !trusted.tenantId().equals(request.tenant_id())
                || !trusted.memberId().equals(request.member_id())
                || !trusted.orgId().equals(request.org_id())
                || !trusted.appId().equals(product.app_id())
                || !entry.entry_id().equals(request.entry_id())
                || !entry.app_id().equals(product.app_id())
                || !trusted.issuer().equals(pool.issuer().value())
                || !trusted.poolId().equals(pool.pool_id().value())) {
            throw fail(ErrorCode.CONTEXT_SUBJECT_MISMATCH, "trusted context does not match request/entry/product/pool");
        }
        PoolSubject subject = new PoolSubject(trusted.poolId(), trusted.userId());
        TenantMembership membership = findActiveMembership(memberships, subject, request.tenant_id());
        if (!membership.member_id().equals(request.member_id())) {
            throw fail(ErrorCode.CONTEXT_SUBJECT_MISMATCH, "member_id does not belong to pool subject/tenant");
        }
        String ref = requireId(newContextRef, ErrorCode.INVALID_INPUT, "context_ref");
        return new ContextResponse(ref, trusted.expiresAt().toString(), trusted.revision(),
                product.app_id(), trusted.requestId());
    }

    public enum BindingMode {
        PREVIEW,
        APPLY
    }

    public record DiffItem(String pool_id, String change) {
        public DiffItem {
            pool_id = requireId(pool_id, ErrorCode.INVALID_POOL, "pool_id");
            if (!Set.of("ADDED", "REMOVED", "MATCHED").contains(change)) {
                throw fail(ErrorCode.INVALID_INPUT, "diff change must be ADDED/REMOVED/MATCHED");
            }
        }
    }

    /** API-024 收窄或同步池请求。 */
    public record BindingSyncRequest(
            String app_id,
            String env,
            String client_id,
            List<PoolId> pools,
            List<PoolId> client_pools,
            BindingMode mode,
            int expected_version) {
        public BindingSyncRequest {
            app_id = requireId(app_id, ErrorCode.INVALID_INPUT, "app_id");
            env = requireId(env, ErrorCode.INVALID_INPUT, "env");
            client_id = requireId(client_id, ErrorCode.INVALID_INPUT, "client_id");
            pools = pools == null ? List.of() : List.copyOf(pools);
            client_pools = client_pools == null ? List.of() : List.copyOf(client_pools);
            Objects.requireNonNull(mode, "mode");
            if (expected_version < 0) {
                throw fail(ErrorCode.INVALID_INPUT, "expected_version must be >= 0");
            }
        }
    }

    public record BindingSyncResult(String status, int version, List<DiffItem> diff, boolean applied) {
        public BindingSyncResult {
            diff = diff == null ? List.of() : List.copyOf(diff);
        }
    }

    private static void checkDistinctPoolList(List<PoolId> pools, String field) {
        if (pools == null || pools.size() > 100) {
            throw fail(ErrorCode.INVALID_INPUT, field + " exceeds max 100");
        }
        Set<PoolId> seen = new LinkedHashSet<>();
        for (PoolId pool : pools) {
            Objects.requireNonNull(pool, "pool");
            if (!seen.add(pool)) {
                throw fail(ErrorCode.DUPLICATE_LIST_ITEM, field + " contains duplicate pool");
            }
        }
    }

    /** API-024：PREVIEW 返回差异且版本不变；APPLY 需 expected_version 一致并返回新版本。 */
    public static BindingSyncResult validateBindingSync(
            ProductRegistration product,
            List<EntryRegistration> entries,
            List<ClientPolicy> policies,
            BindingSyncRequest request) {
        Objects.requireNonNull(product, "product");
        Objects.requireNonNull(request, "request");
        validateProduct(product, entries, policies);
        if (!product.app_id().equals(request.app_id())) {
            throw fail(ErrorCode.APP_OWNERSHIP_MISMATCH, "binding request app_id mismatch");
        }
        ClientPolicy policy = policies.stream()
                .filter(p -> p.app_id().equals(request.app_id()) && p.env().equals(request.env())
                        && p.client_id().equals(request.client_id()))
                .findFirst()
                .orElseThrow(() -> fail(ErrorCode.CLIENT_NOT_REGISTERED, "binding client not registered"));
        checkDistinctPoolList(request.pools(), "pools");
        checkDistinctPoolList(request.client_pools(), "client_pools");
        Set<PoolId> appPools = product.pool_ids();
        Set<PoolId> requestedPools = new LinkedHashSet<>(request.pools());
        Set<PoolId> requestedClientPools = new LinkedHashSet<>(request.client_pools());
        if (!appPools.containsAll(requestedPools)) {
            throw fail(ErrorCode.POOL_BINDING_ESCALATION, "requested pools exceed product pools");
        }
        if (!requestedPools.containsAll(requestedClientPools)) {
            throw fail(ErrorCode.POOL_BINDING_ESCALATION, "client_pools must be subset of pools");
        }
        if (request.expected_version() != policy.version()) {
            throw fail(ErrorCode.VERSION_CONFLICT, "expected_version does not match current client version");
        }
        List<DiffItem> diff = new ArrayList<>();
        TreeSetOfStrings current = new TreeSetOfStrings();
        for (PoolId id : policy.pool_ids()) {
            current.add(id.value());
        }
        for (PoolId desired : requestedClientPools) {
            if (!current.contains(desired.value())) {
                diff.add(new DiffItem(desired.value(), "ADDED"));
            } else {
                diff.add(new DiffItem(desired.value(), "MATCHED"));
            }
        }
        for (PoolId existing : policy.pool_ids()) {
            if (!requestedClientPools.contains(existing)) {
                diff.add(new DiffItem(existing.value(), "REMOVED"));
            }
        }
        diff.sort(Comparator.comparing(DiffItem::pool_id));
        boolean changed = diff.stream().anyMatch(d -> !"MATCHED".equals(d.change()));
        if (request.mode() == BindingMode.APPLY && changed) {
            return new BindingSyncResult("CHANGED", policy.version() + 1, diff, true);
        }
        return new BindingSyncResult(changed ? "DIFF" : "MATCHED", policy.version(), diff, false);
    }

    private static final class TreeSetOfStrings extends java.util.TreeSet<String> {
    }

    /** ProviderPort 五动作的请求/响应值类型；配置对账只走内部端口，不新增 HTTP 地址。 */
    public enum ProviderFailureClass {
        INVALID_REQUEST,
        NOT_FOUND,
        CONFLICT,
        DENIED,
        UNSUPPORTED,
        DRIFT_DETECTED,
        REMOTE_UNAVAILABLE,
        PARTIAL_FAILURE,
        UNKNOWN_RESULT,
        IDEMPOTENCY_CONFLICT,
        DISABLE_REFUSED
    }

    /** ProviderPort 的有类型错误；调用方按类别决定重试、对账或停用增量。 */
    public static final class ProviderException extends Exception {
        private final ProviderFailureClass failure_class;
        private final String code;
        private final boolean retryable;
        private final String request_id;

        public ProviderException(ProviderFailureClass failureClass, String code, boolean retryable, String requestId) {
            super(failureClass + ": " + code);
            this.failure_class = Objects.requireNonNull(failureClass, "failure_class");
            this.code = requireText(code, ErrorCode.INVALID_INPUT, "code");
            this.retryable = retryable;
            this.request_id = requireText(requestId, ErrorCode.INVALID_INPUT, "request_id");
        }

        public ProviderFailureClass failureClass() {
            return failure_class;
        }

        public String code() {
            return code;
        }

        public boolean retryable() {
            return retryable;
        }

        public String requestId() {
            return request_id;
        }
    }

    /** 配置端口五动作：create/read/diff/disable/reconcile。 */
    public interface ProviderPort {
        CreateResult create(CreateRequest request) throws ProviderException;

        ReadResult read(ReadRequest request) throws ProviderException;

        DiffResult diff(DiffRequest request) throws ProviderException;

        DisableResult disable(DisableRequest request) throws ProviderException;

        ReconcileResult reconcile(ReconcileRequest request) throws ProviderException;

        record CreateRequest(String idempotency_key, String request_id, String app_id, String env,
                             String entry_id, ClientPolicy desired, int expected_version) {
        }

        record CreateResult(String provider_id, int version, String status, String request_id) {
        }

        record ReadRequest(String request_id, String app_id, String env, String entry_id, String client_id) {
        }

        record ReadResult(ClientPolicy policy, int provider_version, String status, String request_id) {
        }

        record DiffRequest(String request_id, String app_id, String env, String entry_id, String client_id,
                           ClientPolicy desired) {
        }

        record DiffResult(List<DiffItem> items, boolean matches, String request_id) {
        }

        record DisableRequest(String idempotency_key, String request_id, String app_id, String env,
                              String entry_id, String client_id, int expected_version, String reason) {
        }

        record DisableResult(String status, int version, String request_id) {
        }

        record ReconcileRequest(String idempotency_key, String request_id, String app_id, String env,
                                String entry_id, ClientPolicy desired, int expected_version) {
        }

        record ReconcileResult(String status, int version, List<DiffItem> remaining, String request_id) {
        }
    }

    public record ProtocolEndpoint(String id, String method, String path, String access, String sample) {
    }

    public record AccountCommandSpec(String command, String version, String aggregate, String permission,
                                     boolean idempotent) {
    }

    public record LoginModeSpec(LoginMode mode, String credential_owner, boolean trusted_form,
                                boolean executable_script_allowed) {
    }

    /** 认证协议表 OI01–OI09，与 identity.openapi.json 的 x-hh-protocol-matrix 保持一致。 */
    public static Map<String, ProtocolEndpoint> protocolEndpoints() {
        Map<String, ProtocolEndpoint> out = new LinkedHashMap<>();
        out.put("OI01", new ProtocolEndpoint("OI01", "GET", "/.well-known/openid-configuration", "anonymous",
                "issuer + endpoints + supported algorithms"));
        out.put("OI02", new ProtocolEndpoint("OI02", "GET", "/oauth2/jwks", "anonymous",
                "kid -> public signing keys only"));
        out.put("OI03", new ProtocolEndpoint("OI03", "GET", "/oauth2/authorize", "registered-client",
                "response_type=code + exact redirect_uri + S256 challenge"));
        out.put("OI04", new ProtocolEndpoint("OI04", "POST", "/oauth2/token", "client-authenticated",
                "grant_type=authorization_code + code_verifier"));
        out.put("OI05", new ProtocolEndpoint("OI05", "GET", "/oauth2/userinfo", "bearer-access-token",
                "sub and scope-limited claims"));
        out.put("OI06", new ProtocolEndpoint("OI06", "POST", "/oauth2/token", "confidential-client",
                "grant_type=refresh_token rotation"));
        out.put("OI07", new ProtocolEndpoint("OI07", "POST", "/oauth2/token", "service-client",
                "grant_type=client_credentials"));
        out.put("OI08", new ProtocolEndpoint("OI08", "POST", "/oauth2/revoke", "client-authenticated",
                "idempotent revoke owned token"));
        out.put("OI09", new ProtocolEndpoint("OI09", "POST", "/oauth2/end-session", "trusted-session+csrf",
                "registered post_logout_redirect_uri"));
        return Collections.unmodifiableMap(out);
    }

    /** 版本化账号管理命令（由同源页面后端调用，拒绝不改变业务状态）。 */
    public static Map<String, AccountCommandSpec> accountCommands() {
        Map<String, AccountCommandSpec> out = new LinkedHashMap<>();
        out.put("account.create", new AccountCommandSpec("account.create", "v1", "Account", "pool.account.manage", false));
        out.put("account.bind_login", new AccountCommandSpec("account.bind_login", "v1", "Account", "pool.account.manage", false));
        out.put("account.change_status", new AccountCommandSpec("account.change_status", "v1", "Account", "pool.account.manage", false));
        out.put("account.unlink_login", new AccountCommandSpec("account.unlink_login", "v1", "Account", "pool.account.manage", false));
        out.put("credential.initialize", new AccountCommandSpec("credential.initialize", "v1", "Credential", "self.or.bootstrap", false));
        out.put("credential.change_password", new AccountCommandSpec("credential.change_password", "v1", "Credential", "self.recent-strong-auth", false));
        out.put("credential.start_reset", new AccountCommandSpec("credential.start_reset", "v1", "Credential", "pool.account.manage", false));
        out.put("credential.confirm_reset", new AccountCommandSpec("credential.confirm_reset", "v1", "Credential", "single-use-grant", false));
        out.put("factor.enroll", new AccountCommandSpec("factor.enroll", "v1", "AuthenticationFactor", "self.recent-strong-auth", false));
        out.put("factor.verify", new AccountCommandSpec("factor.verify", "v1", "MfaChallenge", "challenge-ref", false));
        out.put("factor.replace", new AccountCommandSpec("factor.replace", "v1", "AuthenticationFactor", "self.recent-strong-auth", false));
        out.put("session.revoke_all", new AccountCommandSpec("session.revoke_all", "v1", "SessionFamily", "self.high-privilege", true));
        out.put("account.view_self", new AccountCommandSpec("account.view_self", "v1", "Account", "self", true));
        return Collections.unmodifiableMap(out);
    }

    /** 三种登录模式共用同一套身份池隔离与认证策略，凭据只进入 IAM 可信域。 */
    public static Map<String, LoginModeSpec> loginModes() {
        Map<String, LoginModeSpec> out = new LinkedHashMap<>();
        out.put("DEFAULT", new LoginModeSpec(LoginMode.DEFAULT, "IAM", true, false));
        out.put("THEME", new LoginModeSpec(LoginMode.THEME, "IAM", true, false));
        out.put("CUSTOM", new LoginModeSpec(LoginMode.CUSTOM, "IAM", true, false));
        return Collections.unmodifiableMap(out);
    }

    public enum AuditEventType {
        LOGIN_STARTED,
        LOGIN_SUCCEEDED,
        LOGIN_FAILED,
        TOKEN_EXCHANGED,
        TOKEN_REFRESHED,
        TOKEN_REFRESH_REUSED,
        LOGOUT_LOCAL,
        LOGOUT_EXTENDED,
        CONTEXT_CREATED,
        CONFIG_DIFFED,
        CONFIG_RECONCILED,
        CONFIG_DISABLED,
        PROVIDER_FAILURE
    }

    /** 认证审计事件信封：只记录标识与结果，禁止令牌、密码、完整 MFA 值或原始 URL。 */
    public record AuthAuditEvent(String version, String event_type, String request_id, String actor_id,
                                 String pool_id, String outcome, Instant occurred_at) {
        public AuthAuditEvent {
            if (!AUTH_AUDIT_EVENT_VERSION.equals(version)) {
                throw fail(ErrorCode.INVALID_INPUT, "unsupported auth audit event version");
            }
            event_type = requireText(event_type, ErrorCode.INVALID_INPUT, "event_type");
            try {
                AuditEventType.valueOf(event_type);
            } catch (IllegalArgumentException e) {
                throw fail(ErrorCode.INVALID_INPUT, "unknown audit event type: " + event_type);
            }
            request_id = requireId(request_id, ErrorCode.INVALID_INPUT, "request_id");
            actor_id = requireId(actor_id, ErrorCode.INVALID_INPUT, "actor_id");
            pool_id = requireId(pool_id, ErrorCode.INVALID_POOL, "pool_id");
            outcome = requireText(outcome, ErrorCode.INVALID_INPUT, "outcome");
            Objects.requireNonNull(occurred_at, "occurred_at");
        }
    }

    public static AuthAuditEvent auditEvent(AuditEventType type, String requestId, String actorId,
                                            String poolId, String outcome, Instant occurredAt) {
        return new AuthAuditEvent(AUTH_AUDIT_EVENT_VERSION, type.name(), requestId, actorId, poolId, outcome, occurredAt);
    }

    /** 字段归属表：HH 应用与身份中心、HH IAM 认证模块、组织权限中心、入口 BFF 各写各域。 */
    public static Map<String, FieldOwner> fieldOwnership() {
        Map<String, FieldOwner> out = new LinkedHashMap<>();
        out.put("app.*", FieldOwner.APP_IDENTITY_CENTER);
        out.put("entry.*", FieldOwner.APP_IDENTITY_CENTER);
        out.put("client.desired.*", FieldOwner.APP_IDENTITY_CENTER);
        out.put("client.actual.*", FieldOwner.IAM_AUTH_MODULE);
        out.put("pool.definition", FieldOwner.IAM_AUTH_MODULE);
        out.put("pool.mapping.issuer", FieldOwner.APP_IDENTITY_CENTER);
        out.put("pool.mapping.stable_external_id", FieldOwner.APP_IDENTITY_CENTER);
        out.put("pool.mapping.trust_policy", FieldOwner.APP_IDENTITY_CENTER);
        out.put("signing_key.*", FieldOwner.IAM_AUTH_MODULE);
        out.put("token_family.*", FieldOwner.IAM_AUTH_MODULE);
        out.put("sso_session.*", FieldOwner.IAM_AUTH_MODULE);
        out.put("account.password", FieldOwner.IAM_AUTH_MODULE);
        out.put("factor.*", FieldOwner.IAM_AUTH_MODULE);
        out.put("tenant.*", FieldOwner.ORG_PERMISSION_CENTER);
        out.put("member.*", FieldOwner.ORG_PERMISSION_CENTER);
        out.put("assignment.*", FieldOwner.ORG_PERMISSION_CENTER);
        out.put("role.*", FieldOwner.ORG_PERMISSION_CENTER);
        out.put("grant.*", FieldOwner.ORG_PERMISSION_CENTER);
        out.put("bff.session.*", FieldOwner.ENTRY_BFF);
        out.put("bff.login_transaction.*", FieldOwner.ENTRY_BFF);
        out.put("bff.token_handle.*", FieldOwner.ENTRY_BFF);
        return Collections.unmodifiableMap(out);
    }

    /** 公开契约只返回值类型：确认快照不可被调用方改写。 */
    public static Map<String, String> contractSummary() {
        Map<String, String> out = new LinkedHashMap<>();
        out.put("contractVersion", CONTRACT_VERSION);
        out.put("auditEventVersion", AUTH_AUDIT_EVENT_VERSION);
        out.put("clientKinds", List.of(ClientKind.values()).toString());
        out.put("providerActions", "create,read,diff,disable,reconcile");
        out.put("loginModes", String.join(",", loginModes().keySet()));
        out.put("accountCommands", String.join(",", accountCommands().keySet()));
        out.put("protocolEndpoints", String.join(",", protocolEndpoints().keySet()));
        return Collections.unmodifiableMap(out);
    }
}
