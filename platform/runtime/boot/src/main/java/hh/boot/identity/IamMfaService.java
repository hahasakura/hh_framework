package hh.boot.identity;

import java.net.URLEncoder;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.HexFormat;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * H08 MFA（TOTP）装配：成员 TOTP 绑定（待确认/启用/停用）、登录动态码校验（±1 时间窗、5 次失败锁定 5 分钟）
 * 与一次性登录挑战票据（5 分钟有效、绑定池/主体/用途/授权请求）。
 */
@Component
public class IamMfaService {
    private static final Logger log = LoggerFactory.getLogger(IamMfaService.class);
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final String BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    private static final int MAX_FAILURES = 5;
    private static final Duration LOCK_DURATION = Duration.ofMinutes(5);
    private static final Duration TICKET_TTL = Duration.ofMinutes(5);

    public record Enrollment(String secret, String otpauthUri) {
    }

    public record Ticket(String poolId, String subject, String purpose, String requestRef) {
    }

    private record FactorRow(String secret, String status, int failedCount, Instant lockedUntil) {
    }

    private String jdbcUrl;
    private String dbUser;
    private String dbPassword;

    public IamMfaService(@Value("${hh.database.url:}") String databaseUrl) {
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

    /** 返回 ACTIVE / PENDING / NONE。 */
    public String status(String poolId, String subject) {
        FactorRow row = load(poolId, subject);
        return row == null ? "NONE" : row.status();
    }

    /** 单次查询取回全部成员的 MFA 状态（键为 poolId/subject），供管理台批量渲染，避免按成员逐个建连。 */
    public java.util.Map<String, String> statuses() {
        java.util.Map<String, String> result = new java.util.HashMap<>();
        if (!available()) {
            return result;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT pool_id, subject, status FROM iam_mfa.totp_factor");
             ResultSet rs = query.executeQuery()) {
            while (rs.next()) {
                result.put(rs.getString("pool_id") + "/" + rs.getString("subject"), rs.getString("status"));
            }
        } catch (RuntimeException | SQLException failure) {
            throw new IllegalStateException("MFA 状态查询失败：" + failure.getMessage());
        }
        return result;
    }

    public boolean requiresMfa(String poolId, String subject) {
        return "ACTIVE".equals(status(poolId, subject));
    }

    public Enrollment startEnroll(String poolId, String subject, String issuerLabel) {
        if (!available()) {
            throw new IllegalStateException("MFA 存储不可用");
        }
        byte[] raw = new byte[20];
        RANDOM.nextBytes(raw);
        String secret = base32Encode(raw);
        Instant now = Instant.now();
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement upsert = connection.prepareStatement(
                     "INSERT INTO iam_mfa.totp_factor (pool_id, subject, secret, status, failed_count, locked_until, "
                             + "created_at, confirmed_at) VALUES (?, ?, ?, 'PENDING', 0, NULL, ?, NULL) "
                             + "ON CONFLICT (pool_id, subject) DO UPDATE SET secret = EXCLUDED.secret, status = 'PENDING', "
                             + "failed_count = 0, locked_until = NULL, created_at = EXCLUDED.created_at, confirmed_at = NULL")) {
            upsert.setString(1, poolId);
            upsert.setString(2, subject);
            upsert.setString(3, secret);
            upsert.setTimestamp(4, Timestamp.from(now));
            upsert.executeUpdate();
        } catch (RuntimeException | SQLException failure) {
            throw new IllegalStateException("MFA 绑定初始化失败：" + failure.getMessage());
        }
        String issuer = issuerLabel == null || issuerLabel.isBlank() ? "HH IAM" : issuerLabel.trim();
        String label = URLEncoder.encode(issuer, StandardCharsets.UTF_8).replace("+", "%20") + ":"
                + URLEncoder.encode(subject, StandardCharsets.UTF_8).replace("+", "%20");
        String uri = "otpauth://totp/" + label + "?secret=" + secret + "&issuer="
                + URLEncoder.encode(issuer, StandardCharsets.UTF_8).replace("+", "%20")
                + "&algorithm=SHA1&digits=6&period=30";
        return new Enrollment(secret, uri);
    }

    public boolean confirmEnroll(String poolId, String subject, String code, Instant now) {
        if (!available()) {
            throw new IllegalStateException("MFA 存储不可用");
        }
        FactorRow row = load(poolId, subject);
        if (row == null || !"PENDING".equals(row.status())) {
            return false;
        }
        if (!codeMatches(row.secret(), code, now)) {
            return false;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement update = connection.prepareStatement(
                     "UPDATE iam_mfa.totp_factor SET status = 'ACTIVE', confirmed_at = ?, failed_count = 0, "
                             + "locked_until = NULL WHERE pool_id = ? AND subject = ? AND status = 'PENDING'")) {
            update.setTimestamp(1, Timestamp.from(now));
            update.setString(2, poolId);
            update.setString(3, subject);
            return update.executeUpdate() > 0;
        } catch (RuntimeException | SQLException failure) {
            throw new IllegalStateException("MFA 确认失败：" + failure.getMessage());
        }
    }

    public void disable(String poolId, String subject) {
        if (!available()) {
            throw new IllegalStateException("MFA 存储不可用");
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement delete = connection.prepareStatement(
                     "DELETE FROM iam_mfa.totp_factor WHERE pool_id = ? AND subject = ?")) {
            delete.setString(1, poolId);
            delete.setString(2, subject);
            delete.executeUpdate();
        } catch (RuntimeException | SQLException failure) {
            throw new IllegalStateException("MFA 停用失败：" + failure.getMessage());
        }
    }

    /** 校验动态码：±1 时间窗；连续失败 5 次锁定 5 分钟；成功清零失败计数。 */
    public boolean verify(String poolId, String subject, String code, Instant now) {
        FactorRow row = load(poolId, subject);
        if (row == null || !"ACTIVE".equals(row.status())) {
            return false;
        }
        if (row.lockedUntil() != null && now.isBefore(row.lockedUntil())) {
            return false;
        }
        if (codeMatches(row.secret(), code, now)) {
            updateFailureState(poolId, subject, 0, null);
            return true;
        }
        int failures = row.failedCount() + 1;
        Instant lock = failures >= MAX_FAILURES ? now.plus(LOCK_DURATION) : null;
        updateFailureState(poolId, subject, failures, lock);
        return false;
    }

    public String createTicket(String poolId, String subject, String purpose, String requestRef, Instant now) {
        if (!available()) {
            throw new IllegalStateException("MFA 存储不可用");
        }
        byte[] raw = new byte[24];
        RANDOM.nextBytes(raw);
        String ticket = Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement insert = connection.prepareStatement(
                     "INSERT INTO iam_mfa.login_ticket (ticket_hash, pool_id, subject, purpose, request_ref, expires_at, "
                             + "consumed, created_at) VALUES (?, ?, ?, ?, ?, ?, false, ?)")) {
            insert.setString(1, sha256Hex(ticket));
            insert.setString(2, poolId);
            insert.setString(3, subject);
            insert.setString(4, purpose);
            insert.setString(5, requestRef);
            insert.setTimestamp(6, Timestamp.from(now.plus(TICKET_TTL)));
            insert.setTimestamp(7, Timestamp.from(now));
            insert.executeUpdate();
        } catch (RuntimeException | SQLException failure) {
            throw new IllegalStateException("MFA 挑战票据创建失败：" + failure.getMessage());
        }
        return ticket;
    }

    /** 校验挑战票据（不消费）；无效/过期/已消费/用途不符返回 null。 */
    public Ticket peekTicket(String rawTicket, String purpose, Instant now) {
        if (!available() || rawTicket == null || rawTicket.isBlank()) {
            return null;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT pool_id, subject, purpose, request_ref FROM iam_mfa.login_ticket "
                             + "WHERE ticket_hash = ? AND consumed = false AND purpose = ? AND expires_at > ?")) {
            query.setString(1, sha256Hex(rawTicket));
            query.setString(2, purpose);
            query.setTimestamp(3, Timestamp.from(now));
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                return new Ticket(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4));
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("MFA 票据查询失败：{}", failure.getMessage());
            return null;
        }
    }

    public void consumeTicket(String rawTicket) {
        if (!available() || rawTicket == null) {
            return;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement update = connection.prepareStatement(
                     "UPDATE iam_mfa.login_ticket SET consumed = true WHERE ticket_hash = ?")) {
            update.setString(1, sha256Hex(rawTicket));
            update.executeUpdate();
        } catch (RuntimeException | SQLException failure) {
            log.warn("MFA 票据消费失败：{}", failure.getMessage());
        }
    }

    private FactorRow load(String poolId, String subject) {
        if (!available()) {
            return null;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT secret, status, failed_count, locked_until FROM iam_mfa.totp_factor "
                             + "WHERE pool_id = ? AND subject = ?")) {
            query.setString(1, poolId);
            query.setString(2, subject);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                Timestamp locked = rs.getTimestamp(4);
                return new FactorRow(rs.getString(1), rs.getString(2), rs.getInt(3),
                        locked == null ? null : locked.toInstant());
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("MFA 因子读取失败：{}", failure.getMessage());
            return null;
        }
    }

    private void updateFailureState(String poolId, String subject, int failures, Instant lockedUntil) {
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement update = connection.prepareStatement(
                     "UPDATE iam_mfa.totp_factor SET failed_count = ?, locked_until = ? WHERE pool_id = ? AND subject = ?")) {
            update.setInt(1, failures);
            if (lockedUntil == null) {
                update.setNull(2, java.sql.Types.TIMESTAMP_WITH_TIMEZONE);
            } else {
                update.setTimestamp(2, Timestamp.from(lockedUntil));
            }
            update.setString(3, poolId);
            update.setString(4, subject);
            update.executeUpdate();
        } catch (RuntimeException | SQLException failure) {
            log.warn("MFA 失败计数更新异常：{}", failure.getMessage());
        }
    }

    // ---------- TOTP（RFC 6238：HMAC-SHA1 / 30 秒 / 6 位 / ±1 时间窗） ----------

    static boolean codeMatches(String secret, String code, Instant now) {
        if (secret == null || code == null || !code.trim().matches("^\\d{6}$")) {
            return false;
        }
        long step = now.getEpochSecond() / 30L;
        String candidate = code.trim();
        for (long s = step - 1; s <= step + 1; s++) {
            if (totp(secret, s).equals(candidate)) {
                return true;
            }
        }
        return false;
    }

    private static String totp(String secret, long counter) {
        try {
            byte[] key = base32Decode(secret);
            byte[] data = ByteBuffer.allocate(8).putLong(counter).array();
            Mac mac = Mac.getInstance("HmacSHA1");
            mac.init(new SecretKeySpec(key, "HmacSHA1"));
            byte[] hash = mac.doFinal(data);
            int offset = hash[hash.length - 1] & 0x0f;
            int binary = ((hash[offset] & 0x7f) << 24)
                    | ((hash[offset + 1] & 0xff) << 16)
                    | ((hash[offset + 2] & 0xff) << 8)
                    | (hash[offset + 3] & 0xff);
            return String.format("%06d", binary % 1_000_000);
        } catch (Exception failure) {
            throw new IllegalStateException("totp computation failed", failure);
        }
    }

    private static String base32Encode(byte[] data) {
        StringBuilder out = new StringBuilder();
        int buffer = 0;
        int bitsLeft = 0;
        for (byte b : data) {
            buffer = (buffer << 8) | (b & 0xff);
            bitsLeft += 8;
            while (bitsLeft >= 5) {
                out.append(BASE32.charAt((buffer >> (bitsLeft - 5)) & 0x1f));
                bitsLeft -= 5;
            }
        }
        if (bitsLeft > 0) {
            out.append(BASE32.charAt((buffer << (5 - bitsLeft)) & 0x1f));
        }
        return out.toString();
    }

    private static byte[] base32Decode(String text) {
        String clean = text.trim().replace("=", "").toUpperCase(java.util.Locale.ROOT);
        int buffer = 0;
        int bitsLeft = 0;
        byte[] out = new byte[clean.length() * 5 / 8];
        int index = 0;
        for (int i = 0; i < clean.length(); i++) {
            int value = BASE32.indexOf(clean.charAt(i));
            if (value < 0) {
                throw new IllegalArgumentException("invalid base32");
            }
            buffer = (buffer << 5) | value;
            bitsLeft += 5;
            if (bitsLeft >= 8) {
                out[index++] = (byte) ((buffer >> (bitsLeft - 8)) & 0xff);
                bitsLeft -= 8;
            }
        }
        return out;
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception failure) {
            throw new IllegalStateException("sha-256 unavailable", failure);
        }
    }
}
