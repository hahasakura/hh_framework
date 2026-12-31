package hh.serviceaccounts.application;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * H10 独立机器身份与最小范围：API-085 登记、客户端凭据授权（OI07 POST /oauth2/token）、密钥轮换、
 * 停用/撤销代次与受众/范围/动作/表面绑定。跨副本共享权威登记，写操作带版本，审计脱敏（不落秘密原文）。
 * 仅机密机器客户端可获得服务访问令牌；交互客户端、用户凭据/用户代理表面一律拒绝。
 */
public final class ServiceAccounts {
    public static final class ServiceAccountException extends RuntimeException {
        private final String reason;

        public ServiceAccountException(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public record ClientSpec(String clientId, String secretHash, Set<String> audiences, Set<String> scopes,
                             Set<String> actions, String keyRef, Instant expiresAt, boolean interactive,
                             boolean userAgent) {
    }

    public record TokenResponse(String accessToken, String tokenType, long expiresIn, String scope, String audience) {
    }

    public record ServicePrincipal(String clientId, Set<String> scopes, Set<String> actions, int version, String keyRef) {
    }

    public record Audit(long seq, String clientId, String event, int version, String keyRef, String status) {
    }

    private static final String HEADER = "{\"alg\":\"HS256\",\"typ\":\"at+jwt\"}";
    private static final Set<String> FORBIDDEN_ACTIONS = Set.of("user.manage", "user.login", "interactive.login");

    private static final class Account {
        String clientId;
        String secretHash;
        Set<String> audiences;
        Set<String> scopes;
        Set<String> actions;
        String keyRef;
        Instant expiresAt;
        boolean interactive;
        boolean userAgent;
        int version;
        String status;

        Account(ClientSpec spec, int version) {
            this.clientId = spec.clientId();
            this.secretHash = spec.secretHash();
            this.audiences = new LinkedHashSet<>(spec.audiences());
            this.scopes = new LinkedHashSet<>(spec.scopes());
            this.actions = new LinkedHashSet<>(spec.actions());
            this.keyRef = spec.keyRef();
            this.expiresAt = spec.expiresAt();
            this.interactive = spec.interactive();
            this.userAgent = spec.userAgent();
            this.version = version;
            this.status = "ACTIVE";
        }
    }

    /** 共享权威登记（跨副本同一实例引用），保存服务器签名密钥（仅内存测试用途）。 */
    public static final class Registry {
        final Map<String, Account> accounts = new LinkedHashMap<>();
        final List<Audit> audits = new ArrayList<>();
        private final byte[] signingKey;
        private long seq = 0;

        public Registry(byte[] signingKey) {
            this.signingKey = signingKey.clone();
        }

        synchronized Account account(String clientId) {
            Account account = accounts.get(clientId);
            if (account == null) {
                throw new ServiceAccountException("INVALID_CLIENT");
            }
            return account;
        }

        synchronized void audit(String clientId, String event, int version, String keyRef, String status) {
            audits.add(new Audit(++seq, clientId, event, version, keyRef, status));
        }

        synchronized List<Audit> auditsFor(String clientId) {
            return audits.stream().filter(a -> a.clientId().equals(clientId)).toList();
        }
    }

    private final Registry registry;
    private final String issuer;
    private final String tokenEndpoint;
    private final Duration tokenTtl;
    private final int maxScopes;

    public ServiceAccounts(Registry registry, String issuer, String tokenEndpoint, Duration tokenTtl, int maxScopes) {
        if (registry == null || blank(issuer) || blank(tokenEndpoint) || tokenTtl == null || tokenTtl.isZero() || maxScopes <= 0) {
            throw new ServiceAccountException("INVALID_INPUT");
        }
        this.registry = registry;
        this.issuer = issuer;
        this.tokenEndpoint = tokenEndpoint;
        this.tokenTtl = tokenTtl;
        this.maxScopes = maxScopes;
    }

    /** API-085 登记独立机器身份：仅机密客户端；禁止交互登录与用户代理；登记受众、范围、动作、到期与密钥引用。 */
    public int register(ClientSpec spec, Duration secretTtl) {
        if (spec == null || blank(spec.clientId()) || blank(spec.secretHash()) || spec.expiresAt() == null
                || spec.audiences() == null || spec.audiences().isEmpty() || spec.scopes() == null || spec.scopes().isEmpty()
                || spec.actions() == null || spec.actions().isEmpty() || blank(spec.keyRef())) {
            throw new ServiceAccountException("INVALID_INPUT");
        }
        if (spec.interactive() || spec.userAgent()) {
            throw new ServiceAccountException("INTERACTIVE_FORBIDDEN");
        }
        if (!spec.actions().isEmpty() && spec.actions().stream().anyMatch(FORBIDDEN_ACTIONS::contains)) {
            throw new ServiceAccountException("SCOPE_FORBIDDEN");
        }
        if (spec.scopes().size() > maxScopes) {
            throw new ServiceAccountException("SCOPE_TOO_BROAD");
        }
        synchronized (registry) {
            if (registry.accounts.containsKey(spec.clientId())) {
                throw new ServiceAccountException("CLIENT_EXISTS");
            }
            Account account = new Account(spec, 1);
            registry.accounts.put(account.clientId, account);
            registry.audit(account.clientId, "REGISTER", account.version, account.keyRef, account.status);
            return account.version;
        }
    }

    /** 客户端凭据授权端点（OI07 POST /oauth2/token）：仅 client_credentials，返回最小受众范围服务访问令牌。 */
    public TokenResponse token(String grantType, String clientId, String clientSecret, String audience, String scope, Instant now) {
        if (!"client_credentials".equals(grantType)) {
            registry.audit(clientIdOrAnonymous(clientId), "TOKEN_DENIED", 0, "-", "UNSUPPORTED_GRANT");
            throw new ServiceAccountException("UNSUPPORTED_GRANT_TYPE");
        }
        if (blank(clientId) || blank(clientSecret) || blank(audience) || blank(scope) || now == null) {
            throw new ServiceAccountException("INVALID_REQUEST");
        }
        Account account;
        try {
            account = registry.account(clientId);
        } catch (ServiceAccountException error) {
            registry.audit(clientId, "TOKEN_DENIED", 0, "-", error.reason());
            throw error;
        }
        synchronized (registry) {
            if (!"ACTIVE".equals(account.status)) {
                registry.audit(clientId, "TOKEN_DENIED", account.version, account.keyRef, "CLIENT_DISABLED");
                throw new ServiceAccountException("CLIENT_DISABLED");
            }
            if (account.interactive || account.userAgent) {
                registry.audit(clientId, "TOKEN_DENIED", account.version, account.keyRef, "INTERACTIVE_FORBIDDEN");
                throw new ServiceAccountException("INTERACTIVE_FORBIDDEN");
            }
            if (account.expiresAt != null && !now.isBefore(account.expiresAt)) {
                registry.audit(clientId, "TOKEN_DENIED", account.version, account.keyRef, "CLIENT_EXPIRED");
                throw new ServiceAccountException("CLIENT_EXPIRED");
            }
            if (!account.secretHash.equals(sha256(clientSecret))) {
                registry.audit(clientId, "TOKEN_DENIED", account.version, account.keyRef, "INVALID_CLIENT");
                throw new ServiceAccountException("INVALID_CLIENT");
            }
            if (!account.audiences.contains(audience)) {
                registry.audit(clientId, "TOKEN_DENIED", account.version, account.keyRef, "AUDIENCE_NOT_ALLOWED");
                throw new ServiceAccountException("AUDIENCE_NOT_ALLOWED");
            }
            Set<String> requested = new LinkedHashSet<>();
            for (String s : scope.trim().split("\\s+")) {
                if (!s.isBlank()) {
                    requested.add(s);
                }
            }
            if (requested.isEmpty() || requested.size() > maxScopes || !account.scopes.containsAll(requested)) {
                registry.audit(clientId, "TOKEN_DENIED", account.version, account.keyRef, "SCOPE_NOT_ALLOWED");
                throw new ServiceAccountException("SCOPE_NOT_ALLOWED");
            }
            long iat = now.getEpochSecond();
            long exp = now.plus(tokenTtl).getEpochSecond();
            String payload = "{\"iss\":\"" + issuer + "\",\"aud\":\"" + audience + "\",\"sub\":\"" + account.clientId
                    + "\",\"client_id\":\"" + account.clientId + "\",\"token_use\":\"service\",\"scope\":\""
                    + String.join(" ", requested) + "\",\"iat\":" + iat + ",\"exp\":" + exp + ",\"ver\":"
                    + account.version + ",\"key_ref\":\"" + account.keyRef + "\",\"jti\":\"svc-" + now.toEpochMilli() + "-" + registry.audits.size() + "\"}";
            String token = b64(HEADER.getBytes(StandardCharsets.UTF_8)) + "." + b64(payload.getBytes(StandardCharsets.UTF_8));
            token += "." + b64(hmac(token));
            registry.audit(account.clientId, "TOKEN_ISSUED", account.version, account.keyRef, "ACTIVE");
            return new TokenResponse(token, "Bearer", tokenTtl.toSeconds(), String.join(" ", requested), audience);
        }
    }

    /** 资源服务校验服务访问令牌：签名、方法/类型、撤销代次、停用/到期、受众/范围/登记动作。 */
    public ServicePrincipal authorize(String token, String audience, String requiredScope, String action, Instant now) {
        if (blank(token) || blank(audience) || now == null) {
            throw new ServiceAccountException("TOKEN_MALFORMED");
        }
        String[] parts = token.split("\\.");
        if (parts.length != 3) {
            throw new ServiceAccountException("TOKEN_MALFORMED");
        }
        String header;
        String payload;
        try {
            header = new String(Base64.getUrlDecoder().decode(parts[0]), StandardCharsets.UTF_8);
            payload = new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8);
        } catch (RuntimeException error) {
            throw new ServiceAccountException("TOKEN_MALFORMED");
        }
        if (!"HS256".equals(field(header, "alg")) || !"at+jwt".equals(field(header, "typ"))) {
            throw new ServiceAccountException("ALG_NOT_ALLOWED");
        }
        if (!"service".equals(field(payload, "token_use"))) {
            throw new ServiceAccountException("WRONG_TOKEN_TYPE");
        }
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(registry.signingKey, "HmacSHA256"));
            byte[] expected = mac.doFinal((parts[0] + "." + parts[1]).getBytes(StandardCharsets.US_ASCII));
            if (!MessageDigest.isEqual(expected, Base64.getUrlDecoder().decode(parts[2]))) {
                throw new ServiceAccountException("SIGNATURE_INVALID");
            }
        } catch (ServiceAccountException error) {
            throw error;
        } catch (Exception error) {
            throw new ServiceAccountException("SIGNATURE_INVALID");
        }
        String tokenUse = field(payload, "token_use");
        if (!"service".equals(tokenUse)) {
            // 用户令牌/用户代理凭据不能替代服务身份
            throw new ServiceAccountException("WRONG_TOKEN_TYPE");
        }
        if (!issuer.equals(field(payload, "iss")) || !audience.equals(field(payload, "aud"))) {
            throw new ServiceAccountException("AUDIENCE_MISMATCH");
        }
        Long exp = number(payload, "exp");
        if (exp == null || exp <= now.getEpochSecond()) {
            throw new ServiceAccountException("TOKEN_EXPIRED");
        }
        String clientId = field(payload, "client_id");
        Account account = registry.account(clientId);
        synchronized (registry) {
            if (!"ACTIVE".equals(account.status)) {
                throw new ServiceAccountException("CLIENT_DISABLED");
            }
            Long ver = number(payload, "ver");
            if (ver == null || ver != account.version) {
                throw new ServiceAccountException("REVOKED_VERSION");
            }
            if (account.expiresAt != null && !now.isBefore(account.expiresAt)) {
                throw new ServiceAccountException("CLIENT_EXPIRED");
            }
            if (!account.audiences.contains(audience)) {
                throw new ServiceAccountException("AUDIENCE_NOT_ALLOWED");
            }
            Set<String> scopes = splitScope(field(payload, "scope"));
            if ((requiredScope != null && !requiredScope.isBlank() && !scopes.contains(requiredScope))
                    || !account.scopes.containsAll(scopes)) {
                throw new ServiceAccountException("SCOPE_NOT_ALLOWED");
            }
            if (action != null && !action.isBlank() && (!account.actions.contains(action) || FORBIDDEN_ACTIONS.contains(action))) {
                throw new ServiceAccountException("ACTION_NOT_ALLOWED");
            }
            return new ServicePrincipal(clientId, Set.copyOf(scopes), Set.copyOf(account.actions), account.version, account.keyRef);
        }
    }

    /** 令牌仅代表服务身份，不得打开用户管理页面/用户代理表面。 */
    public String openUserManagementPage(String token, Instant now) {
        if (token != null && !token.isBlank()) {
            try {
                authorize(token, issuer, null, null, now);
            } catch (ServiceAccountException ignored) {
                // 即使令牌有效也无用户表面权限，统一拒绝
            }
        }
        throw new ServiceAccountException("SURFACE_FORBIDDEN");
    }

    /** 轮换密钥引用：版本递增使旧秘密与旧令牌立即失效，跨副本共享登记同步生效。 */
    public int rotate(String actor, String clientId, String newSecretHash, String newKeyRef) {
        if (blank(actor) || blank(newSecretHash) || blank(newKeyRef)) {
            throw new ServiceAccountException("INVALID_INPUT");
        }
        synchronized (registry) {
            Account account = registry.account(clientId);
            account.secretHash = newSecretHash;
            account.keyRef = newKeyRef;
            account.version++;
            registry.audit(clientId, "ROTATE", account.version, account.keyRef, account.status);
            return account.version;
        }
    }

    /** 停用机器身份：版本递增并置 DISABLED，旧凭据与已签发令牌跨副本拒绝。 */
    public int disable(String actor, String clientId) {
        if (blank(actor)) {
            throw new ServiceAccountException("INVALID_INPUT");
        }
        synchronized (registry) {
            Account account = registry.account(clientId);
            account.status = "DISABLED";
            account.version++;
            registry.audit(clientId, "DISABLE", account.version, account.keyRef, account.status);
            return account.version;
        }
    }

    public List<Audit> audits(String clientId) {
        return registry.auditsFor(clientId);
    }

    public static String hashSecret(String secret) {
        return sha256(secret);
    }

    private static String sha256(String value) {
        try {
            return Base64.getUrlEncoder().withoutPadding().encodeToString(
                    MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private byte[] hmac(String input) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(registry.signingKey, "HmacSHA256"));
            return mac.doFinal(input.getBytes(StandardCharsets.US_ASCII));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private static Set<String> splitScope(String scope) {
        Set<String> set = new LinkedHashSet<>();
        if (scope != null) {
            for (String s : scope.trim().split("\\s+")) {
                if (!s.isBlank()) {
                    set.add(s);
                }
            }
        }
        return set;
    }

    private static String field(String json, String key) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("\"" + java.util.regex.Pattern.quote(key) + "\"\\s*:\\s*\"([^\"]*)\"")
                .matcher(json);
        return m.find() ? m.group(1) : null;
    }

    private static Long number(String json, String key) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("\"" + java.util.regex.Pattern.quote(key) + "\"\\s*:\\s*(\\d+)")
                .matcher(json);
        return m.find() ? Long.parseLong(m.group(1)) : null;
    }

    private static String clientIdOrAnonymous(String clientId) {
        return clientId == null || clientId.isBlank() ? "anonymous" : clientId;
    }

    private static boolean blank(String v) {
        return v == null || v.isBlank();
    }

    private static String b64(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }
}
