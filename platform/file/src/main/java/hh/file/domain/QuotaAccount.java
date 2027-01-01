package hh.file.domain;

import java.time.Duration;
import java.time.Instant;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * S04 文件配额账户：按租户原子预占、确认与超时释放；同一 hold_key 幂等且不重复扣减，
 * 超额、非法类型或超限大小拒绝时保持零增量；并发上传由同步临界区串行裁决。
 */
public final class QuotaAccount {
    public static final class QuotaException extends RuntimeException {
        private final String reason;

        public QuotaException(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public enum HoldStatus { RESERVED, CONFIRMED, RELEASED }

    public record HoldSnapshot(String holdKey, long bytes, String mime, HoldStatus status, Instant expiresAt) {
    }

    public record Usage(long quotaBytes, long confirmedBytes, long reservedBytes, long availableBytes, long maxFileBytes) {
    }

    private static final class Hold {
        String key;
        long bytes;
        String mime;
        HoldStatus status;
        Instant expiresAt;
    }

    private final String tenantId;
    private final Set<String> allowedMimes = new LinkedHashSet<>();
    private final Map<String, Hold> holds = new LinkedHashMap<>();
    private long quotaBytes;
    private long maxFileBytes;
    private long confirmedBytes;
    private long reservedBytes;

    public QuotaAccount(String tenantId, long quotaBytes, long maxFileBytes, Collection<String> allowedMimes) {
        if (tenantId == null || tenantId.isBlank() || quotaBytes < 0 || maxFileBytes <= 0
                || allowedMimes == null || allowedMimes.isEmpty()) {
            throw new QuotaException("INVALID_INPUT");
        }
        this.tenantId = tenantId;
        this.quotaBytes = quotaBytes;
        this.maxFileBytes = maxFileBytes;
        for (String mime : allowedMimes) {
            if (mime == null || mime.isBlank()) throw new QuotaException("INVALID_INPUT");
            allowedMimesCheck(mime);
            this.allowedMimes.add(mime.trim().toLowerCase());
        }
    }

    /** 预占配额：校验租户配额、单文件上限与 MIME 白名单；同键同参数幂等返回，不重复扣减。 */
    public synchronized HoldSnapshot reserve(String holdKey, long bytes, String mime, Instant now, Duration ttl) {
        if (holdKey == null || holdKey.isBlank() || bytes <= 0 || mime == null || mime.isBlank()
                || now == null || ttl == null || ttl.isNegative() || ttl.isZero()) {
            throw new QuotaException("INVALID_INPUT");
        }
        releaseExpiredInternal(now);
        String normalizedMime = mime.trim().toLowerCase();
        Hold existing = holds.get(holdKey);
        if (existing != null) {
            if (existing.bytes == bytes && Objects.equals(existing.mime, normalizedMime)) {
                return snapshot(existing);
            }
            throw new QuotaException("HOLD_KEY_CONFLICT");
        }
        if (!allowedMimes.contains(normalizedMime)) throw new QuotaException("MIME_NOT_ALLOWED");
        if (bytes > maxFileBytes) throw new QuotaException("FILE_TOO_LARGE");
        if (confirmedBytes + reservedBytes + bytes > quotaBytes) throw new QuotaException("QUOTA_EXCEEDED");

        Hold hold = new Hold();
        hold.key = holdKey;
        hold.bytes = bytes;
        hold.mime = normalizedMime;
        hold.status = HoldStatus.RESERVED;
        hold.expiresAt = now.plus(ttl);
        holds.put(holdKey, hold);
        reservedBytes += bytes;
        return snapshot(hold);
    }

    /** 确认预占：过期占用先释放且只释放一次；重复确认保持幂等，不重复计入已用。 */
    public synchronized HoldSnapshot confirm(String holdKey, Instant now) {
        if (holdKey == null || holdKey.isBlank() || now == null) throw new QuotaException("INVALID_INPUT");
        Hold hold = holds.get(holdKey);
        if (hold == null) throw new QuotaException("HOLD_NOT_FOUND");
        if (hold.status == HoldStatus.CONFIRMED) return snapshot(hold);
        if (hold.status == HoldStatus.RELEASED) throw new QuotaException("HOLD_RELEASED");
        if (!now.isBefore(hold.expiresAt)) {
            releaseInternal(hold);
            throw new QuotaException("HOLD_EXPIRED");
        }
        reservedBytes -= hold.bytes;
        confirmedBytes += hold.bytes;
        hold.status = HoldStatus.CONFIRMED;
        return snapshot(hold);
    }

    /** 显式释放未确认预占；重复释放幂等返回 false，已确认占用不允许退回。 */
    public synchronized boolean release(String holdKey, Instant now) {
        if (holdKey == null || holdKey.isBlank() || now == null) throw new QuotaException("INVALID_INPUT");
        Hold hold = holds.get(holdKey);
        if (hold == null) throw new QuotaException("HOLD_NOT_FOUND");
        if (hold.status == HoldStatus.CONFIRMED) throw new QuotaException("HOLD_ALREADY_CONFIRMED");
        if (hold.status == HoldStatus.RELEASED) return false;
        if (!now.isBefore(hold.expiresAt)) {
            releaseInternal(hold);
            return true;
        }
        releaseInternal(hold);
        return true;
    }

    /** 清理全部到期未确认预占，返回本次实际释放的占用数；重复调用不会二次释放。 */
    public synchronized int releaseExpired(Instant now) {
        if (now == null) throw new QuotaException("INVALID_INPUT");
        return releaseExpiredInternal(now);
    }

    public synchronized HoldSnapshot snapshot(String holdKey) {
        Hold hold = holds.get(holdKey);
        if (hold == null) throw new QuotaException("HOLD_NOT_FOUND");
        return snapshot(hold);
    }

    public synchronized Usage usage() {
        return new Usage(quotaBytes, confirmedBytes, reservedBytes,
                quotaBytes - confirmedBytes - reservedBytes, maxFileBytes);
    }

    public String tenantId() {
        return tenantId;
    }

    public synchronized void updatePolicy(long quotaBytes, long maxFileBytes, Collection<String> allowedMimes) {
        if (quotaBytes < 0 || maxFileBytes <= 0 || allowedMimes == null || allowedMimes.isEmpty()) {
            throw new QuotaException("INVALID_INPUT");
        }
        if (quotaBytes < confirmedBytes + reservedBytes) throw new QuotaException("QUOTA_BELOW_USAGE");
        Set<String> next = new LinkedHashSet<>();
        for (String mime : allowedMimes) {
            if (mime == null || mime.isBlank()) throw new QuotaException("INVALID_INPUT");
            next.add(mime.trim().toLowerCase());
        }
        this.quotaBytes = quotaBytes;
        this.maxFileBytes = maxFileBytes;
        this.allowedMimes.clear();
        this.allowedMimes.addAll(next);
    }

    private int releaseExpiredInternal(Instant now) {
        int count = 0;
        for (Hold hold : holds.values()) {
            if (hold.status == HoldStatus.RESERVED && !now.isBefore(hold.expiresAt)) {
                releaseInternal(hold);
                count++;
            }
        }
        return count;
    }

    private void releaseInternal(Hold hold) {
        reservedBytes -= hold.bytes;
        if (reservedBytes < 0) reservedBytes = 0;
        hold.status = HoldStatus.RELEASED;
    }

    private static void allowedMimesCheck(String mime) {
        if (mime.contains("/") && mime.trim().isEmpty()) throw new QuotaException("INVALID_INPUT");
    }

    private static HoldSnapshot snapshot(Hold hold) {
        return new HoldSnapshot(hold.key, hold.bytes, hold.mime, hold.status, hold.expiresAt);
    }
}
