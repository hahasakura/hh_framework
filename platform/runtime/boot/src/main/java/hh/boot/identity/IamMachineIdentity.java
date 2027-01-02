package hh.boot.identity;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * H10 机器身份（client_credentials）：持久化机器客户端登记、密钥轮换/启停与访问令牌签发（RS256 at+jwt）。
 * 客户端密钥仅保存加盐 SHA-256 摘要；访问令牌有效期 10 分钟，受众/作用域必须落在登记白名单内。
 */
@Component
public class IamMachineIdentity {
    private static final Logger log = LoggerFactory.getLogger(IamMachineIdentity.class);
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final long TOKEN_TTL_SECONDS = 600;

    public record MachineView(String clientId, String name, Set<String> scopes, Set<String> audiences, boolean enabled,
                              int version, Instant createdAt) {
    }

    public record Registered(MachineView client, String secret) {
    }

    public record TokenResult(int status, Map<String, Object> body, String error) {
    }

    private String jdbcUrl;
    private String dbUser;
    private String dbPassword;
    private final IamIdentity iam;

    public IamMachineIdentity(@Value("${hh.database.url:}") String databaseUrl, IamIdentity iam) {
        this.iam = iam;
        String[] db = IamIdentity.parseDatabaseUrl(databaseUrl);
        if (db != null) {
            jdbcUrl = db[0];
            dbUser = db[1];
            dbPassword = db[2];
        }
    }

    public boolean available() {
        return jdbcUrl != null;
    }

    public List<MachineView> list() {
        List<MachineView> rows = new ArrayList<>();
        if (!available()) {
            return rows;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT client_id, name, scopes, audiences, enabled, version, created_at "
                             + "FROM iam_machine.machine_client ORDER BY client_id");
             ResultSet rs = query.executeQuery()) {
            while (rs.next()) {
                rows.add(new MachineView(rs.getString(1), rs.getString(2), split(rs.getString(3)),
                        split(rs.getString(4)), rs.getBoolean(5), rs.getInt(6), rs.getTimestamp(7).toInstant()));
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("IAM 机器客户端加载失败：{}", failure.getMessage());
        }
        return rows;
    }

    public synchronized Registered register(String clientId, String name, String scopesRaw, String audiencesRaw) {
        if (!available()) {
            throw new IllegalStateException("机器身份存储不可用");
        }
        String id = clientId == null ? "" : clientId.trim();
        if (!id.matches("^[a-z][a-z0-9_-]{2,31}$")) {
            throw new IllegalArgumentException("客户端标识需为 3-32 位小写字母/数字/_/-，且以字母开头");
        }
        String displayName = name == null || name.isBlank() ? id : name.trim();
        Set<String> scopes = parseScopeList(scopesRaw, "read:orders");
        Set<String> audiences = parseAudienceList(audiencesRaw, "https://api.hahasakura.com");
        String salt = randomHex(8);
        String secret = randomSecret();
        String hash = secretHash(salt, secret);
        Instant now = Instant.now();
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement insert = connection.prepareStatement(
                     "INSERT INTO iam_machine.machine_client (client_id, name, secret_salt, secret_hash, scopes, "
                             + "audiences, enabled, version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, true, 1, ?, ?)")) {
            insert.setString(1, id);
            insert.setString(2, displayName);
            insert.setString(3, salt);
            insert.setString(4, hash);
            insert.setString(5, String.join(" ", scopes));
            insert.setString(6, String.join(",", audiences));
            insert.setTimestamp(7, Timestamp.from(now));
            insert.setTimestamp(8, Timestamp.from(now));
            insert.executeUpdate();
        } catch (SQLException failure) {
            if (failure.getSQLState() != null && failure.getSQLState().startsWith("23")) {
                throw new IllegalArgumentException("机器客户端已存在：" + id);
            }
            throw new IllegalStateException("机器客户端保存失败：" + failure.getMessage());
        }
        return new Registered(new MachineView(id, displayName, scopes, audiences, true, 1, now), secret);
    }

    public synchronized String rotateSecret(String clientId) {
        if (!available()) {
            throw new IllegalStateException("机器身份存储不可用");
        }
        String salt = randomHex(8);
        String secret = randomSecret();
        String hash = secretHash(salt, secret);
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement update = connection.prepareStatement(
                     "UPDATE iam_machine.machine_client SET secret_salt = ?, secret_hash = ?, version = version + 1, "
                             + "updated_at = ? WHERE client_id = ?")) {
            update.setString(1, salt);
            update.setString(2, hash);
            update.setTimestamp(3, Timestamp.from(Instant.now()));
            update.setString(4, clientId == null ? "" : clientId.trim());
            if (update.executeUpdate() == 0) {
                throw new IllegalArgumentException("机器客户端不存在：" + clientId);
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("机器客户端密钥轮换失败：" + failure.getMessage());
        }
        return secret;
    }

    public synchronized void toggle(String clientId, boolean enable) {
        if (!available()) {
            throw new IllegalStateException("机器身份存储不可用");
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement update = connection.prepareStatement(
                     "UPDATE iam_machine.machine_client SET enabled = ?, version = version + 1, updated_at = ? "
                             + "WHERE client_id = ?")) {
            update.setBoolean(1, enable);
            update.setTimestamp(2, Timestamp.from(Instant.now()));
            update.setString(3, clientId == null ? "" : clientId.trim());
            if (update.executeUpdate() == 0) {
                throw new IllegalArgumentException("机器客户端不存在：" + clientId);
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("机器客户端状态更新失败：" + failure.getMessage());
        }
    }

    /** client_credentials 授权：校验客户端密钥/状态/作用域/受众后签发 RS256 访问令牌。 */
    public TokenResult issueToken(String clientId, String clientSecret, String requestedScope, String requestedAudience,
                                  Instant now) {
        if (!available()) {
            return error(503, "server_error");
        }
        MachineView client;
        String storedHash;
        String storedSalt;
        boolean enabled;
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT client_id, name, secret_salt, secret_hash, scopes, audiences, enabled, version, created_at "
                             + "FROM iam_machine.machine_client WHERE client_id = ?")) {
            query.setString(1, clientId == null ? "" : clientId);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return error(401, "invalid_client");
                }
                storedSalt = rs.getString(3);
                storedHash = rs.getString(4);
                enabled = rs.getBoolean(7);
                client = new MachineView(rs.getString(1), rs.getString(2), split(rs.getString(5)), split(rs.getString(6)),
                        enabled, rs.getInt(8), rs.getTimestamp(9).toInstant());
            }
        } catch (RuntimeException | SQLException failure) {
            return error(500, "server_error");
        }
        if (clientSecret == null || !MessageDigest.isEqual(
                secretHash(storedSalt, clientSecret).getBytes(StandardCharsets.UTF_8),
                storedHash.getBytes(StandardCharsets.UTF_8))) {
            return error(401, "invalid_client");
        }
        if (!enabled) {
            return error(401, "invalid_client");
        }
        Set<String> grantedScopes = new LinkedHashSet<>();
        if (requestedScope == null || requestedScope.isBlank()) {
            grantedScopes.addAll(client.scopes());
        } else {
            for (String part : requestedScope.trim().split("[\\s,]+")) {
                if (part.isBlank()) {
                    continue;
                }
                if (!client.scopes().contains(part)) {
                    return error(400, "invalid_scope");
                }
                grantedScopes.add(part);
            }
        }
        if (grantedScopes.isEmpty()) {
            return error(400, "invalid_scope");
        }
        String audience;
        if (requestedAudience == null || requestedAudience.isBlank()) {
            audience = client.audiences().iterator().next();
        } else {
            if (!client.audiences().contains(requestedAudience.trim())) {
                return error(400, "invalid_target");
            }
            audience = requestedAudience.trim();
        }
        if (iam.signer() == null) {
            return error(503, "server_error");
        }
        Map<String, Object> claims = new LinkedHashMap<>();
        claims.put("iss", IamIdentity.POOL_ISSUER);
        claims.put("sub", client.clientId());
        claims.put("aud", audience);
        claims.put("iat", now.getEpochSecond());
        claims.put("exp", now.plusSeconds(TOKEN_TTL_SECONDS).getEpochSecond());
        claims.put("token_use", "access");
        claims.put("jti", "mch_" + randomHex(12));
        claims.put("client_id", client.clientId());
        claims.put("scope", String.join(" ", grantedScopes));
        claims.put("client_type", "machine");
        String token;
        try {
            token = iam.signer().sign(IamIdentity.POOL_ID, "access", claims);
        } catch (RuntimeException failure) {
            return error(500, "server_error");
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("access_token", token);
        body.put("token_type", "Bearer");
        body.put("expires_in", TOKEN_TTL_SECONDS);
        body.put("scope", String.join(" ", grantedScopes));
        body.put("audience", audience);
        return new TokenResult(200, body, null);
    }

    private static TokenResult error(int status, String code) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("error", code);
        return new TokenResult(status, body, code);
    }

    private static Set<String> parseScopeList(String raw, String fallback) {
        Set<String> values = new LinkedHashSet<>();
        if (raw != null && !raw.isBlank()) {
            for (String part : raw.trim().split("[\\s,]+")) {
                if (part.matches("^[A-Za-z0-9_.:-]{1,64}$")) {
                    values.add(part);
                }
            }
        }
        if (values.isEmpty()) {
            values.add(fallback);
        }
        return values;
    }

    private static Set<String> parseAudienceList(String raw, String fallback) {
        Set<String> values = new LinkedHashSet<>();
        if (raw != null && !raw.isBlank()) {
            for (String part : raw.trim().split("[\\s,]+")) {
                if (!part.isBlank() && part.length() <= 200) {
                    values.add(part);
                }
            }
        }
        if (values.isEmpty()) {
            values.add(fallback);
        }
        return values;
    }

    private static Set<String> split(String raw) {
        Set<String> values = new LinkedHashSet<>();
        if (raw == null || raw.isBlank()) {
            return values;
        }
        for (String part : raw.trim().split("[\\s,]+")) {
            if (!part.isBlank()) {
                values.add(part);
            }
        }
        return values;
    }

    private static String randomHex(int bytes) {
        byte[] buf = new byte[bytes];
        RANDOM.nextBytes(buf);
        return HexFormat.of().formatHex(buf);
    }

    private static String randomSecret() {
        byte[] buf = new byte[24];
        RANDOM.nextBytes(buf);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(buf);
    }

    private static String secretHash(String salt, String secret) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest((salt + ":" + secret).getBytes(StandardCharsets.UTF_8)));
        } catch (Exception failure) {
            throw new IllegalStateException("sha-256 unavailable", failure);
        }
    }
}
