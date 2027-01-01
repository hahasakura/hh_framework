package hh.factors.application;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Properties;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * H08 MFA 因子域：可信域内因子绑定、一次性挑战（绑定主体/池/用途/时限）、失败窗口与安全替换。
 * 首次引导限定安装资格；日常变更要求近期强认证；遗失全部因子转独立核验，不提供自助绕过。
 */
public final class Factors {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]{0,62}$");
    private static final Pattern SAFE = Pattern.compile("^[A-Za-z0-9_.:@-]{1,128}$");
    private static final Set<String> PURPOSES = Set.of("BOOTSTRAP", "ENROLL", "VERIFY", "REPLACE");
    private static final Set<String> FACTOR_TYPES = Set.of("TOTP", "WEBAUTHN");
    private static final Set<String> TABLES = Set.of("mfa_factor", "mfa_challenge", "mfa_throttle", "mfa_replacement", "mfa_event");
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Duration CHALLENGE_TTL = Duration.ofSeconds(300);
    private static final Duration STRONG_AUTH_WINDOW = Duration.ofSeconds(300);
    private static final Duration FAILURE_WINDOW = Duration.ofSeconds(600);
    private static final int MAX_ATTEMPTS = 5;

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;
    private final InstallEligibilityPort eligibility;
    private final StrongAuthPort strongAuth;
    private final FactorProofPort proofs;
    private final SessionRevokerPort sessionRevoker;
    private final IndependentVerificationPort independentVerification;

    /** 错误码：全部为稳定枚举名，拒绝矩阵与事件记录复用。 */
    public enum ErrorCode {
        INVALID_INPUT, NOT_ELIGIBLE, STRONG_AUTH_REQUIRED, ALREADY_ENROLLED, NO_ACTIVE_FACTOR, SELF_SERVICE_FORBIDDEN,
        TOO_MANY_ATTEMPTS, CHALLENGE_NOT_FOUND, POOL_MISMATCH, SUBJECT_MISMATCH, PURPOSE_MISMATCH, FACTOR_MISMATCH,
        TOKEN_MISMATCH, CHALLENGE_REPLAY, CHALLENGE_EXPIRED, CHALLENGE_NOT_PENDING, INVALID_PROOF, SESSION_REVOKE_FAILED
    }

    public static final class FactorException extends RuntimeException {
        private final ErrorCode errorCode;

        public FactorException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** 安装资格端口：首次引导（BOOTSTRAP）必须由安装流程授予资格。 */
    public interface InstallEligibilityPort {
        boolean eligible(String poolId);
    }

    /** 近期强认证端口：日常变更（ENROLL/REPLACE）需要窗口内已完成强身份认证。 */
    public interface StrongAuthPort {
        StrongAuth recent(String poolId, String subject, Instant now);
    }

    public record StrongAuth(String ref, Instant authenticatedAt) {
    }

    /** 因子证明与绑定端口：校验用户提交的因子证明，并生成新的因子引用。 */
    public interface FactorProofPort {
        boolean verify(String poolId, String subject, String factorType, String factorId, String proof, Instant now);

        String bind(String poolId, String subject, String factorType, String label);
    }

    /** 会话撤销端口：替换成功后撤销旧会话。 */
    public interface SessionRevokerPort {
        void revokeSessions(String poolId, String subject, String reason);
    }

    /** 独立核验端口：遗失全部因子时转独立核验流程，不提供自助绕过。 */
    public interface IndependentVerificationPort {
        String request(String poolId, String subject, Instant now);
    }

    public record BeginRequest(String poolId, String subject, String purpose, String factorType, String label) {
    }

    public record ConfirmRequest(String poolId, String subject, String challengeId, String token, String purpose,
                                 String factorType, String proof) {
    }

    public record Challenge(String challengeId, String token, String poolId, String subject, String purpose,
                            String factorType, Instant expiresAt) {
    }

    public record FactorView(String factorId, String poolId, String subject, String factorType, String label,
                             String status, int version, String replacedBy, Instant createdAt) {
    }

    public record RecoveryHandoff(String handoffRef, String poolId, String subject) {
    }

    public record MigrationResult(String schema, String target, int applied, int historyRows) {
    }

    private Factors(String jdbcUrl, String user, String password, String schema, InstallEligibilityPort eligibility,
                    StrongAuthPort strongAuth, FactorProofPort proofs, SessionRevokerPort sessionRevoker,
                    IndependentVerificationPort independentVerification) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new IllegalArgumentException("unsafe schema");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
        this.eligibility = eligibility;
        this.strongAuth = strongAuth;
        this.proofs = proofs;
        this.sessionRevoker = sessionRevoker;
        this.independentVerification = independentVerification;
    }

    public static Factors of(String jdbcUrl, String user, String password, String schema,
                             InstallEligibilityPort eligibility, StrongAuthPort strongAuth, FactorProofPort proofs,
                             SessionRevokerPort sessionRevoker, IndependentVerificationPort independentVerification) {
        return new Factors(jdbcUrl, user, password, schema, eligibility, strongAuth, proofs, sessionRevoker,
                independentVerification);
    }

    // ---------- 挑战创建 ----------

    /** 创建绑定池、主体、用途、因子类型与时限的一次性挑战；令牌仅返回一次、库中只存摘要。 */
    public Challenge beginChallenge(BeginRequest req, Instant now) {
        String poolId = req.poolId();
        String subject = req.subject();
        String purpose = req.purpose();
        String factorType = req.factorType();
        if (!valid(poolId) || !valid(subject) || purpose == null || !PURPOSES.contains(purpose)
                || factorType == null || !FACTOR_TYPES.contains(factorType)) {
            eventLater(poolId, subject, "-", "CHALLENGE", "DENIED", "INVALID_INPUT");
            throw new FactorException(ErrorCode.INVALID_INPUT, "invalid challenge request");
        }
        try {
            // 自助绕过一律拒绝：首次引导需安装资格，日常变更需近期强认证，验证需现有活动因子
            if ("BOOTSTRAP".equals(purpose)) {
                if (!eligibility.eligible(poolId)) {
                    eventLater(poolId, subject, "-", "CHALLENGE", "DENIED", "NOT_ELIGIBLE");
                    throw new FactorException(ErrorCode.NOT_ELIGIBLE, "install eligibility required");
                }
                if (activeFactorCount(poolId, subject) > 0) {
                    eventLater(poolId, subject, "-", "CHALLENGE", "DENIED", "ALREADY_ENROLLED");
                    throw new FactorException(ErrorCode.ALREADY_ENROLLED, "factor already bound");
                }
            } else if ("ENROLL".equals(purpose) || "REPLACE".equals(purpose)) {
                requireRecentStrongAuth(poolId, subject, now);
                if ("REPLACE".equals(purpose) && activeFactorCount(poolId, subject) == 0) {
                    eventLater(poolId, subject, "-", "CHALLENGE", "DENIED", "NO_ACTIVE_FACTOR");
                    throw new FactorException(ErrorCode.NO_ACTIVE_FACTOR, "no active factor to replace");
                }
            } else if ("VERIFY".equals(purpose) && activeFactorCount(poolId, subject) == 0) {
                // 遗失全部因子：转独立核验，不允许自助重新绑定
                eventLater(poolId, subject, "-", "GUIDANCE", "DELEGATED", "INDEPENDENT_VERIFICATION");
                throw new FactorException(ErrorCode.NO_ACTIVE_FACTOR, "independent verification required");
            }
            Instant lockedUntil = lockedUntil(poolId, subject, purpose);
            if (lockedUntil != null && now.isBefore(lockedUntil)) {
                eventLater(poolId, subject, "-", "CHALLENGE", "DENIED", "TOO_MANY_ATTEMPTS");
                throw new FactorException(ErrorCode.TOO_MANY_ATTEMPTS, "failure window locked");
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
        String challengeId = newId();
        byte[] raw = new byte[32];
        RANDOM.nextBytes(raw);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
        Instant expiresAt = now.plus(CHALLENGE_TTL);
        String sql = "INSERT INTO " + table("mfa_challenge") + " (challenge_id, token_hash, pool_id, subject, purpose, "
                + "factor_type, status, attempt_count, max_attempts, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?, ?)";
        try (Connection connection = connect(); PreparedStatement insert = connection.prepareStatement(sql)) {
            insert.setString(1, challengeId);
            insert.setString(2, sha256Hex(token));
            insert.setString(3, poolId);
            insert.setString(4, subject);
            insert.setString(5, purpose);
            insert.setString(6, factorType);
            insert.setInt(7, MAX_ATTEMPTS);
            insert.setTimestamp(8, Timestamp.from(now));
            insert.setTimestamp(9, Timestamp.from(expiresAt));
            insert.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("challenge insert failed");
        }
        eventLater(poolId, subject, "-", "CHALLENGE", "SUCCESS", "CREATED");
        return new Challenge(challengeId, token, poolId, subject, purpose, factorType, expiresAt);
    }

    // ---------- 挑战确认与因子绑定/替换 ----------

    /** 确认挑战：校验绑定、时限、重放、证明与失败窗口，并在单事务内消费挑战与变更绑定。 */
    public FactorView confirm(ConfirmRequest req, Instant now) {
        if (!valid(req.poolId()) || !valid(req.subject()) || req.challengeId() == null || req.token() == null
                || req.purpose() == null || req.factorType() == null) {
            throw new FactorException(ErrorCode.INVALID_INPUT, "invalid confirm request");
        }
        try (Connection connection = connect()) {
            connection.setAutoCommit(false);
            try {
                ConfirmOutcome outcome = confirmInTx(connection, req, now);
                if (outcome.failure != null) {
                    if (outcome.eventReason != null) {
                        event(connection, req.poolId(), req.subject(), outcome.factorId, outcome.stage, "DENIED",
                                outcome.eventReason);
                    }
                    connection.commit();
                    throw outcome.failure;
                }
                connection.commit();
                return outcome.factor;
            } catch (FactorException failure) {
                if (!connection.isClosed() && connection.getAutoCommit() == false) {
                    try {
                        connection.rollback();
                    } catch (SQLException ignored) {
                        // 已提交的拒绝路径回滚为空操作
                    }
                }
                throw failure;
            } catch (RuntimeException | SQLException failure) {
                try {
                    connection.rollback();
                } catch (SQLException ignored) {
                    // 回滚失败不掩盖原始异常
                }
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("transaction failed");
        }
    }

    private static final class ConfirmOutcome {
        FactorView factor;
        FactorException failure;
        String stage;
        String eventReason;
        String factorId = "-";
    }

    private ConfirmOutcome confirmInTx(Connection connection, ConfirmRequest req, Instant now) throws SQLException {
        ConfirmOutcome outcome = new ConfirmOutcome();
        StoredChallenge challenge;
        try (PreparedStatement query = connection.prepareStatement("SELECT * FROM " + table("mfa_challenge")
                + " WHERE challenge_id = ? FOR UPDATE")) {
            query.setString(1, req.challengeId());
            try (ResultSet rs = query.executeQuery()) {
                challenge = rs.next() ? StoredChallenge.read(rs) : null;
            }
        }
        if (challenge == null) {
            outcome.failure = new FactorException(ErrorCode.CHALLENGE_NOT_FOUND, "challenge not found");
            outcome.stage = "CHALLENGE";
            outcome.eventReason = "NOT_FOUND";
            return outcome;
        }
        // 绑定校验：池、主体、用途、因子类型、令牌摘要任一不符均拒绝且不改变挑战状态
        if (!challenge.poolId.equals(req.poolId())) {
            return deny(outcome, ErrorCode.POOL_MISMATCH, "CHALLENGE", "POOL_MISMATCH", "-");
        }
        if (!challenge.subject.equals(req.subject())) {
            return deny(outcome, ErrorCode.SUBJECT_MISMATCH, "CHALLENGE", "SUBJECT_MISMATCH", "-");
        }
        if (!challenge.purpose.equals(req.purpose())) {
            return deny(outcome, ErrorCode.PURPOSE_MISMATCH, "CHALLENGE", "PURPOSE_MISMATCH", "-");
        }
        if (!challenge.factorType.equals(req.factorType())) {
            return deny(outcome, ErrorCode.FACTOR_MISMATCH, "CHALLENGE", "FACTOR_MISMATCH", "-");
        }
        if (!MessageDigest.isEqual(sha256Hex(req.token()).getBytes(StandardCharsets.UTF_8),
                challenge.tokenHash.getBytes(StandardCharsets.UTF_8))) {
            return deny(outcome, ErrorCode.TOKEN_MISMATCH, "CHALLENGE", "TOKEN_MISMATCH", "-");
        }
        // 重放与并发重复确认：仅 PENDING 可消费
        if (!"PENDING".equals(challenge.status)) {
            ErrorCode code = "CONFIRMED".equals(challenge.status) ? ErrorCode.CHALLENGE_REPLAY : ErrorCode.CHALLENGE_NOT_PENDING;
            return deny(outcome, code, "CHALLENGE", "CONFIRMED".equals(challenge.status) ? "REPLAY" : "NOT_PENDING", "-");
        }
        if (!now.isBefore(challenge.expiresAt)) {
            updateChallenge(connection, challenge.id, "EXPIRED", null);
            return deny(outcome, ErrorCode.CHALLENGE_EXPIRED, "CHALLENGE", "EXPIRED", "-");
        }
        Instant lockedUntil = lockedUntilInTx(connection, req.poolId(), req.subject(), req.purpose());
        if (lockedUntil != null && now.isBefore(lockedUntil)) {
            return deny(outcome, ErrorCode.TOO_MANY_ATTEMPTS, "CHALLENGE", "TOO_MANY_ATTEMPTS", "-");
        }
        String activeType = "VERIFY".equals(req.purpose()) ? req.factorType() : null;
        FactorView active = activeFactor(connection, req.poolId(), req.subject(), activeType);
        String proofFor = "VERIFY".equals(req.purpose()) ? active == null ? null : active.factorId() : null;
        if (proofFor == null && "VERIFY".equals(req.purpose())) {
            return deny(outcome, ErrorCode.NO_ACTIVE_FACTOR, "GUIDANCE", "INDEPENDENT_VERIFICATION", "-");
        }
        boolean proofOk;
        try {
            proofOk = proofs.verify(req.poolId(), req.subject(), req.factorType(), proofFor, req.proof(), now);
        } catch (RuntimeException failure) {
            proofOk = false;
        }
        if (!proofOk) {
            int attempts = challenge.attempts + 1;
            String status = attempts >= challenge.maxAttempts ? "FAILED" : "PENDING";
            try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("mfa_challenge")
                    + " SET attempt_count = ?, status = ? WHERE challenge_id = ?")) {
                update.setInt(1, attempts);
                update.setString(2, status);
                update.setString(3, challenge.id);
                update.executeUpdate();
            }
            recordFailure(connection, req.poolId(), req.subject(), req.purpose(), now);
            boolean locked = status.equals("FAILED");
            outcome.failure = new FactorException(locked ? ErrorCode.TOO_MANY_ATTEMPTS : ErrorCode.INVALID_PROOF,
                    locked ? "failure window triggered" : "invalid proof");
            outcome.stage = "CHALLENGE";
            outcome.eventReason = locked ? "FAILED_WINDOW" : "INVALID_PROOF";
            return outcome;
        }
        // 证明通过后按用途校验当前资格/强认证/现有绑定，任一失败均不产生未授权状态变化
        if ("BOOTSTRAP".equals(req.purpose())) {
            if (!eligibility.eligible(req.poolId())) {
                return deny(outcome, ErrorCode.NOT_ELIGIBLE, "CHALLENGE", "NOT_ELIGIBLE", "-");
            }
            if (active != null) {
                return deny(outcome, ErrorCode.ALREADY_ENROLLED, "CHALLENGE", "ALREADY_ENROLLED", "-");
            }
        } else if ("ENROLL".equals(req.purpose()) || "REPLACE".equals(req.purpose())) {
            StrongAuth fresh = recentStrongAuthOrNull(req.poolId(), req.subject(), now);
            if (fresh == null) {
                return deny(outcome, ErrorCode.STRONG_AUTH_REQUIRED, "CHALLENGE", "STRONG_AUTH_REQUIRED", "-");
            }
            if ("REPLACE".equals(req.purpose()) && active == null) {
                return deny(outcome, ErrorCode.NO_ACTIVE_FACTOR, "GUIDANCE", "INDEPENDENT_VERIFICATION", "-");
            }
        }
        // 单向消费：仅 PENDING → CONFIRMED 可成功，并发下由行锁与条件更新保证只消费一次
        if (!consumeChallenge(connection, challenge.id, now)) {
            return deny(outcome, ErrorCode.CHALLENGE_REPLAY, "CHALLENGE", "REPLAY", "-");
        }
        if ("VERIFY".equals(req.purpose())) {
            resetThrottle(connection, req.poolId(), req.subject(), req.purpose());
            event(connection, req.poolId(), req.subject(), active.factorId(), "VERIFY", "SUCCESS", "CONFIRMED");
            outcome.factor = active;
            return outcome;
        }
        String newFactorId = proofs.bind(req.poolId(), req.subject(), req.factorType(), "");
        if (newFactorId == null || newFactorId.isBlank()) {
            throw new IllegalStateException("factor bind failed");
        }
        if ("REPLACE".equals(req.purpose())) {
            int newVersion = active.version() + 1;
            insertFactor(connection, newFactorId, req, "ACTIVE", newVersion, null, now);
            try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("mfa_factor")
                    + " SET status = 'REPLACED', replaced_by = ?, updated_at = ? WHERE factor_id = ? AND status = 'ACTIVE'")) {
                update.setString(1, newFactorId);
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, active.factorId());
                if (update.executeUpdate() != 1) {
                    throw new IllegalStateException("replace conflict");
                }
            }
            String replacementId = newId();
            StrongAuth fresh = recentStrongAuthOrNull(req.poolId(), req.subject(), now);
            try (PreparedStatement insert = connection.prepareStatement("INSERT INTO " + table("mfa_replacement")
                    + " (replacement_id, pool_id, subject, old_factor_id, new_factor_id, strong_auth_ref, status, created_at) "
                    + "VALUES (?, ?, ?, ?, ?, ?, 'COMPLETED', ?)")) {
                insert.setString(1, replacementId);
                insert.setString(2, req.poolId());
                insert.setString(3, req.subject());
                insert.setString(4, active.factorId());
                insert.setString(5, newFactorId);
                insert.setString(6, fresh == null ? "-" : fresh.ref());
                insert.setTimestamp(7, Timestamp.from(now));
                insert.executeUpdate();
            }
            // 替换成功必须撤销旧会话；撤销失败则整体回滚并保留原绑定
            try {
                sessionRevoker.revokeSessions(req.poolId(), req.subject(), "FACTOR_REPLACED");
            } catch (RuntimeException failure) {
                connection.rollback();
                eventLater(req.poolId(), req.subject(), active.factorId(), "REPLACE", "ERROR", "SESSION_REVOKE_FAILED");
                throw new FactorException(ErrorCode.SESSION_REVOKE_FAILED, "session revocation failed");
            }
            event(connection, req.poolId(), req.subject(), active.factorId(), "REPLACE", "SUCCESS", "COMPLETED");
            event(connection, req.poolId(), req.subject(), newFactorId, "FACTOR", "SUCCESS", "BOUND");
            event(connection, req.poolId(), req.subject(), "-", "SESSION", "SUCCESS", "REVOKED");
            resetThrottle(connection, req.poolId(), req.subject(), req.purpose());
            outcome.factor = new FactorView(newFactorId, req.poolId(), req.subject(), req.factorType(), "",
                    "ACTIVE", newVersion, null, now);
            return outcome;
        }
        insertFactor(connection, newFactorId, req, "ACTIVE", 1, null, now);
        String reason = "BOOTSTRAP".equals(req.purpose()) ? "BOOTSTRAP_BOUND" : "BOUND";
        event(connection, req.poolId(), req.subject(), newFactorId, "FACTOR", "SUCCESS", reason);
        resetThrottle(connection, req.poolId(), req.subject(), req.purpose());
        outcome.factor = new FactorView(newFactorId, req.poolId(), req.subject(), req.factorType(), "",
                "ACTIVE", 1, null, now);
        return outcome;
    }

    private static ConfirmOutcome deny(ConfirmOutcome outcome, ErrorCode code, String stage, String reason, String factorId) {
        outcome.failure = new FactorException(code, code.name());
        outcome.stage = stage;
        outcome.eventReason = reason;
        outcome.factorId = factorId;
        return outcome;
    }

    private void insertFactor(Connection connection, String factorId, ConfirmRequest req, String status, int version,
                              String replacedBy, Instant now) throws SQLException {
        String sql = "INSERT INTO " + table("mfa_factor") + " (factor_id, pool_id, subject, factor_type, label, status, "
                + "version, replaced_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)";
        try (PreparedStatement insert = connection.prepareStatement(sql)) {
            insert.setString(1, factorId);
            insert.setString(2, req.poolId());
            insert.setString(3, req.subject());
            insert.setString(4, req.factorType());
            insert.setString(5, "");
            insert.setString(6, status);
            insert.setInt(7, version);
            insert.setString(8, replacedBy);
            insert.setTimestamp(9, Timestamp.from(now));
            insert.setTimestamp(10, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private void updateChallenge(Connection connection, String challengeId, String status, Instant consumedAt)
            throws SQLException {
        try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("mfa_challenge")
                + " SET status = ?, consumed_at = ? WHERE challenge_id = ?")) {
            update.setString(1, status);
            update.setTimestamp(2, consumedAt == null ? null : Timestamp.from(consumedAt));
            update.setString(3, challengeId);
            update.executeUpdate();
        }
    }

    private boolean consumeChallenge(Connection connection, String challengeId, Instant now) throws SQLException {
        try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("mfa_challenge")
                + " SET status = 'CONFIRMED', consumed_at = ? WHERE challenge_id = ? AND status = 'PENDING'")) {
            update.setTimestamp(1, Timestamp.from(now));
            update.setString(2, challengeId);
            return update.executeUpdate() == 1;
        }
    }

    // ---------- 独立核验转交 ----------

    /** 遗失全部因子：转交独立核验流程并返回转交编号，不修改因子绑定、不提供自助绕过。 */
    public RecoveryHandoff requestIndependentVerification(String poolId, String subject, Instant now) {
        if (!valid(poolId) || !valid(subject)) {
            throw new FactorException(ErrorCode.INVALID_INPUT, "invalid recovery request");
        }
        String ref = independentVerification.request(poolId, subject, now);
        if (ref == null || ref.isBlank()) {
            throw new IllegalStateException("independent verification unavailable");
        }
        eventLater(poolId, subject, "-", "RECOVERY", "DELEGATED", "INDEPENDENT_VERIFICATION");
        return new RecoveryHandoff(ref, poolId, subject);
    }

    // ---------- 失败窗口 ----------

    private void recordFailure(Connection connection, String poolId, String subject, String purpose, Instant now)
            throws SQLException {
        Window current = window(connection, poolId, subject, purpose);
        Instant windowStart = now;
        int failures = 0;
        if (current != null && now.isBefore(current.windowStartedAt.plus(FAILURE_WINDOW))) {
            windowStart = current.windowStartedAt;
            failures = current.failures;
        }
        failures += 1;
        Instant lockedUntil = failures >= MAX_ATTEMPTS ? windowStart.plus(FAILURE_WINDOW) : windowStart;
        String sql = "INSERT INTO " + table("mfa_throttle") + " (pool_id, subject, purpose, window_started_at, failures, locked_until) "
                + "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (pool_id, subject, purpose) DO UPDATE SET "
                + "window_started_at = EXCLUDED.window_started_at, failures = EXCLUDED.failures, locked_until = EXCLUDED.locked_until";
        try (PreparedStatement upsert = connection.prepareStatement(sql)) {
            upsert.setString(1, poolId);
            upsert.setString(2, subject);
            upsert.setString(3, purpose);
            upsert.setTimestamp(4, Timestamp.from(windowStart));
            upsert.setInt(5, failures);
            upsert.setTimestamp(6, Timestamp.from(lockedUntil));
            upsert.executeUpdate();
        }
    }

    private void resetThrottle(Connection connection, String poolId, String subject, String purpose) throws SQLException {
        try (PreparedStatement delete = connection.prepareStatement("DELETE FROM " + table("mfa_throttle")
                + " WHERE pool_id = ? AND subject = ? AND purpose = ?")) {
            delete.setString(1, poolId);
            delete.setString(2, subject);
            delete.setString(3, purpose);
            delete.executeUpdate();
        }
    }

    private record Window(Instant windowStartedAt, int failures, Instant lockedUntil) {
    }

    private Window window(Connection connection, String poolId, String subject, String purpose) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement("SELECT window_started_at, failures, locked_until FROM "
                + table("mfa_throttle") + " WHERE pool_id = ? AND subject = ? AND purpose = ?")) {
            query.setString(1, poolId);
            query.setString(2, subject);
            query.setString(3, purpose);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? new Window(rs.getTimestamp(1).toInstant(), rs.getInt(2), rs.getTimestamp(3).toInstant()) : null;
            }
        }
    }

    private Instant lockedUntil(String poolId, String subject, String purpose) throws SQLException {
        try (Connection connection = connect()) {
            Window current = window(connection, poolId, subject, purpose);
            return current == null ? null : current.lockedUntil;
        }
    }

    private Instant lockedUntilInTx(Connection connection, String poolId, String subject, String purpose) throws SQLException {
        Window current = window(connection, poolId, subject, purpose);
        return current == null ? null : current.lockedUntil;
    }

    // ---------- 强认证与活动因子查询 ----------

    private StrongAuth recentStrongAuthOrNull(String poolId, String subject, Instant now) {
        StrongAuth auth;
        try {
            auth = strongAuth.recent(poolId, subject, now);
        } catch (RuntimeException failure) {
            return null;
        }
        if (auth == null || auth.authenticatedAt() == null) {
            return null;
        }
        if (auth.authenticatedAt().isAfter(now.plusSeconds(30))) {
            return null;
        }
        if (Duration.between(auth.authenticatedAt(), now).compareTo(STRONG_AUTH_WINDOW) > 0) {
            return null;
        }
        return auth;
    }

    private void requireRecentStrongAuth(String poolId, String subject, Instant now) {
        if (recentStrongAuthOrNull(poolId, subject, now) == null) {
            eventLater(poolId, subject, "-", "CHALLENGE", "DENIED", "STRONG_AUTH_REQUIRED");
            throw new FactorException(ErrorCode.STRONG_AUTH_REQUIRED, "recent strong authentication required");
        }
    }

    private int activeFactorCount(String poolId, String subject) throws SQLException {
        try (Connection connection = connect()) {
            return activeFactor(connection, poolId, subject) == null ? 0 : 1;
        }
    }

    private FactorView activeFactor(Connection connection, String poolId, String subject) throws SQLException {
        return activeFactor(connection, poolId, subject, null);
    }

    private FactorView activeFactor(Connection connection, String poolId, String subject, String factorType)
            throws SQLException {
        // 多因子并存时按类型匹配待验证因子，并固定排序保证选择确定
        String sql = "SELECT factor_id, pool_id, subject, factor_type, label, "
                + "status, version, replaced_by, created_at FROM " + table("mfa_factor")
                + " WHERE pool_id = ? AND subject = ? AND status = 'ACTIVE'"
                + (factorType == null ? "" : " AND factor_type = ?")
                + " ORDER BY created_at, factor_id FOR UPDATE";
        try (PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, poolId);
            query.setString(2, subject);
            if (factorType != null) {
                query.setString(3, factorType);
            }
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                Timestamp created = rs.getTimestamp(9);
                return new FactorView(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                        rs.getString(5), rs.getString(6), rs.getInt(7), rs.getString(8),
                        created == null ? null : created.toInstant());
            }
        }
    }

    // ---------- 查询与证据辅助 ----------

    public List<FactorView> factors(String poolId, String subject) {
        List<FactorView> rows = new ArrayList<>();
        String sql = "SELECT factor_id, pool_id, subject, factor_type, label, status, version, replaced_by, created_at FROM "
                + table("mfa_factor") + " WHERE pool_id = ? AND subject = ? ORDER BY created_at, factor_id";
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, poolId);
            query.setString(2, subject);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    Timestamp created = rs.getTimestamp(9);
                    rows.add(new FactorView(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            rs.getString(5), rs.getString(6), rs.getInt(7), rs.getString(8),
                            created == null ? null : created.toInstant()));
                }
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
        return rows;
    }

    public String challengeStatus(String challengeId) {
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(
                "SELECT status FROM " + table("mfa_challenge") + " WHERE challenge_id = ?")) {
            query.setString(1, challengeId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? rs.getString(1) : null;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    public int challengeAttempts(String challengeId) {
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(
                "SELECT attempt_count FROM " + table("mfa_challenge") + " WHERE challenge_id = ?")) {
            query.setString(1, challengeId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? rs.getInt(1) : -1;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    public List<String> events() {
        List<String> rows = new ArrayList<>();
        try (Connection connection = connect();
             Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery("SELECT stage || '|' || result || '|' || reason FROM "
                     + table("mfa_event") + " ORDER BY id")) {
            while (rs.next()) {
                rows.add(rs.getString(1));
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
        return rows;
    }

    /** 替换记录脱敏视图：旧因子>新因子|状态|强认证引用。 */
    public List<String> replacementRows(String poolId, String subject) {
        List<String> rows = new ArrayList<>();
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(
                "SELECT old_factor_id || '>' || new_factor_id || '|' || status || '|' || strong_auth_ref FROM "
                        + table("mfa_replacement") + " WHERE pool_id = ? AND subject = ? ORDER BY created_at")) {
            query.setString(1, poolId);
            query.setString(2, subject);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    rows.add(rs.getString(1));
                }
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
        return rows;
    }

    public int countRows(String tableName) {
        if (!TABLES.contains(tableName)) {
            throw new IllegalArgumentException("unsupported table");
        }
        try (Connection connection = connect();
             Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery("SELECT count(*) FROM " + table(tableName))) {
            rs.next();
            return rs.getInt(1);
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    private static final class StoredChallenge {
        String id;
        String tokenHash;
        String poolId;
        String subject;
        String purpose;
        String factorType;
        String status;
        int attempts;
        int maxAttempts;
        Instant expiresAt;

        static StoredChallenge read(ResultSet rs) throws SQLException {
            StoredChallenge c = new StoredChallenge();
            c.id = rs.getString("challenge_id");
            c.tokenHash = rs.getString("token_hash");
            c.poolId = rs.getString("pool_id");
            c.subject = rs.getString("subject");
            c.purpose = rs.getString("purpose");
            c.factorType = rs.getString("factor_type");
            c.status = rs.getString("status");
            c.attempts = rs.getInt("attempt_count");
            c.maxAttempts = rs.getInt("max_attempts");
            c.expiresAt = rs.getTimestamp("expires_at").toInstant();
            return c;
        }
    }

    // ---------- 事件记录与基础工具 ----------

    private void event(Connection connection, String poolId, String subject, String factorId, String stage,
                       String result, String reason) throws SQLException {
        insertEvent(connection, poolId, subject, factorId, stage, result, reason);
    }

    private void eventLater(String poolId, String subject, String factorId, String stage, String result, String reason) {
        try (Connection connection = connect()) {
            insertEvent(connection, poolId, subject, factorId, stage, result, reason);
        } catch (SQLException failure) {
            throw new IllegalStateException("event write failed");
        }
    }

    private void insertEvent(Connection connection, String poolId, String subject, String factorId, String stage,
                             String result, String reason) throws SQLException {
        String sql = "INSERT INTO " + table("mfa_event") + " (pool_id, subject, factor_id, stage, result, reason) "
                + "VALUES (?, ?, ?, ?, ?, ?)";
        try (PreparedStatement insert = connection.prepareStatement(sql)) {
            insert.setString(1, poolId == null || poolId.isBlank() ? "-" : poolId);
            insert.setString(2, subject == null || subject.isBlank() ? "-" : subject);
            insert.setString(3, factorId == null || factorId.isBlank() ? "-" : factorId);
            insert.setString(4, stage);
            insert.setString(5, result);
            insert.setString(6, reason);
            insert.executeUpdate();
        }
    }

    private Connection connect() throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(jdbcUrl, props);
    }

    private String table(String name) {
        return "\"" + schema + "\"." + name;
    }

    private static boolean valid(String value) {
        return value != null && SAFE.matcher(value).matches();
    }

    private static String newId() {
        byte[] bytes = new byte[16];
        RANDOM.nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    // ---------- 迁移入口 ----------

    public static MigrationResult migrate(String jdbcUrl, String user, String password, String schema,
                                          String filesystemLocation, String target) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new IllegalArgumentException("unsafe schema");
        }
        var config = org.flywaydb.core.Flyway.configure()
                .dataSource(jdbcUrl, user, password)
                .schemas(schema).defaultSchema(schema)
                .locations("filesystem:" + filesystemLocation)
                .createSchemas(false).cleanDisabled(true).validateOnMigrate(true);
        if (target != null) {
            config.target(target);
        }
        var result = config.load().migrate();
        int rows;
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        try (Connection connection = DriverManager.getConnection(jdbcUrl, props);
             Statement statement = connection.createStatement();
             ResultSet count = statement.executeQuery("SELECT count(*) FROM \"" + schema + "\".flyway_schema_history")) {
            count.next();
            rows = count.getInt(1);
        } catch (SQLException error) {
            throw new IllegalStateException("migration history unavailable");
        }
        return new MigrationResult(schema, target == null ? "latest" : target, result.migrationsExecuted, rows);
    }
}
