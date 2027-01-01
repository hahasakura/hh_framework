package hh.numbering.domain;

import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import java.util.function.Function;
import java.util.function.Supplier;

/**
 * S03 通用业务编号：按租户 + 编码 + 周期分区独立递增，跨期自动重置；同键重试返回原结果，
 * 同键异参明确拒绝；序列耗尽拒绝且不消耗；他租户同编码互不消耗本租户序列；并发请求同步分配不重复。
 */
public final class NumberSequence {
    public static final class NumberingException extends RuntimeException {
        private final String reason;
        public NumberingException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Numbered(String number, String tenantId, String code, String period, long sequence) {
    }

    private static final class Partition {
        long current;
        final long max;
        Partition(long max) { this.max = max; }
    }

    private static final class IdemEntry {
        final String fingerprint;
        final Numbered result;
        IdemEntry(String fingerprint, Numbered result) { this.fingerprint = fingerprint; this.result = result; }
    }

    private final Supplier<Instant> clock;
    private final Function<Instant, String> periodResolver;
    private final Map<String, Partition> partitions = new LinkedHashMap<>();
    private final Map<String, IdemEntry> idempotency = new LinkedHashMap<>();
    private final Map<String, Long> maxByCode = new LinkedHashMap<>();
    private static final DateTimeFormatter MONTH = DateTimeFormatter.ofPattern("yyyyMM").withZone(ZoneOffset.UTC);

    public NumberSequence(Supplier<Instant> clock, Function<Instant, String> periodResolver) {
        if (clock == null || periodResolver == null) throw new NumberingException("INVALID_INPUT");
        this.clock = clock;
        this.periodResolver = periodResolver;
    }

    public NumberSequence(Supplier<Instant> clock) {
        this(clock, instant -> MONTH.format(instant));
    }

    /** 登记编码及序列上限（默认 999999）；上限用于耗尽场景，配置后立即生效。 */
    public synchronized void configure(String tenantId, String code, long max) {
        if (blank(tenantId) || blank(code) || max <= 0) throw new NumberingException("INVALID_INPUT");
        // 配置按租户 + 编码隔离，避免一租户调整上限影响其他租户同编码序列
        maxByCode.put(tenantId + "|" + code, max);
    }

    /** 分配编号：同一幂等键同参数返回原结果不重复消耗；同键异参拒绝；耗尽拒绝且不递增。 */
    public synchronized Numbered issue(String tenantId, String code, String idemKey, String params) {
        if (blank(tenantId) || blank(code) || blank(idemKey)) throw new NumberingException("INVALID_INPUT");
        String fingerprint = tenantId + "|" + code + "|" + Objects.toString(params, "");
        String idemScope = tenantId + "|" + idemKey;
        IdemEntry existing = idempotency.get(idemScope);
        if (existing != null) {
            if (!existing.fingerprint.equals(fingerprint)) {
                // 同键异参明确拒绝，不改变既有结果与序列
                throw new NumberingException("IDEMPOTENCY_CONFLICT");
            }
            return existing.result;
        }
        String period = periodResolver.apply(clock.get());
        String key = tenantId + "|" + code + "|" + period;
        long max = maxByCode.getOrDefault(tenantId + "|" + code, 999999L);
        Partition partition = partitions.computeIfAbsent(key, k -> new Partition(max));
        if (partition.max != max) {
            throw new NumberingException("CONFIG_CONFLICT");
        }
        if (partition.current >= partition.max) {
            throw new NumberingException("SEQUENCE_EXHAUSTED");
        }
        partition.current++;
        String number = code + "-" + period + "-" + String.format("%06d", partition.current);
        Numbered result = new Numbered(number, tenantId, code, period, partition.current);
        idempotency.put(idemScope, new IdemEntry(fingerprint, result));
        return result;
    }

    /** 当前分区已分配到的序号（未分配为 0）。 */
    public synchronized long current(String tenantId, String code) {
        String period = periodResolver.apply(clock.get());
        Partition p = partitions.get(tenantId + "|" + code + "|" + period);
        return p == null ? 0 : p.current;
    }

    private static boolean blank(String v) { return v == null || v.isBlank(); }
}
