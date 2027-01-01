package hh.file.domain;

import static org.junit.jupiter.api.Assertions.*;

import hh.file.domain.QuotaAccount.HoldStatus;
import hh.file.domain.QuotaAccount.QuotaException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

class QuotaAccountTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");

    private static QuotaAccount account(long quota, long maxFile) {
        return new QuotaAccount("T1", quota, maxFile, List.of("text/plain", "image/png"));
    }

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (QuotaException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01ReserveConfirmReleaseIdempotentAndExpiredReleasedOnce() {
        QuotaAccount quota = account(100, 60);
        QuotaAccount.HoldSnapshot first = quota.reserve("hold-1", 40, "text/plain", T0, Duration.ofSeconds(10));
        assertEquals(HoldStatus.RESERVED, first.status());
        assertEquals(40, quota.usage().reservedBytes());
        // 同键同参数重复预占不重复扣减
        quota.reserve("hold-1", 40, "text/plain", T0.plusSeconds(1), Duration.ofSeconds(10));
        assertEquals(40, quota.usage().reservedBytes());
        assertTrue(quota.release("hold-1", T0.plusSeconds(2)));
        assertEquals(0, quota.usage().reservedBytes());
        assertFalse(quota.release("hold-1", T0.plusSeconds(3)));

        quota.reserve("hold-2", 60, "image/png", T0, Duration.ofSeconds(20));
        QuotaAccount.HoldSnapshot confirmed = quota.confirm("hold-2", T0.plusSeconds(1));
        assertEquals(HoldStatus.CONFIRMED, confirmed.status());
        assertEquals(60, quota.usage().confirmedBytes());
        assertEquals(0, quota.usage().reservedBytes());
        assertEquals(40, quota.usage().availableBytes());
        // 重复确认幂等，不重复计入已用；已确认不允许释放
        quota.confirm("hold-2", T0.plusSeconds(2));
        assertEquals(60, quota.usage().confirmedBytes());
        assertReason("HOLD_ALREADY_CONFIRMED", () -> quota.release("hold-2", T0.plusSeconds(2)));

        quota.reserve("hold-3", 30, "text/plain", T0, Duration.ofSeconds(5));
        assertEquals(1, quota.releaseExpired(T0.plusSeconds(6)));
        assertEquals(0, quota.releaseExpired(T0.plusSeconds(7)));
        assertEquals(0, quota.usage().reservedBytes());
        assertEquals(HoldStatus.RELEASED, quota.snapshot("hold-3").status());
    }

    @Test
    void ac02RejectsOverQuotaMimeSizeConflictAndExpiredConfirmWithZeroSideEffect() {
        QuotaAccount quota = account(90, 50);
        assertReason("MIME_NOT_ALLOWED", () -> quota.reserve("m1", 10, "application/x-msdownload", T0, Duration.ofSeconds(10)));
        assertReason("FILE_TOO_LARGE", () -> quota.reserve("m2", 51, "text/plain", T0, Duration.ofSeconds(10)));
        assertEquals(0, quota.usage().reservedBytes());
        quota.reserve("ok", 50, "text/plain", T0, Duration.ofSeconds(10));
        assertReason("QUOTA_EXCEEDED", () -> quota.reserve("over", 41, "text/plain", T0, Duration.ofSeconds(10)));
        assertReason("HOLD_KEY_CONFLICT", () -> quota.reserve("ok", 49, "text/plain", T0, Duration.ofSeconds(10)));
        assertEquals(50, quota.usage().reservedBytes());
        quota.confirm("ok", T0.plusSeconds(1));
        assertEquals(50, quota.usage().confirmedBytes());
        quota.reserve("late", 10, "text/plain", T0, Duration.ofSeconds(2));
        assertReason("HOLD_EXPIRED", () -> quota.confirm("late", T0.plusSeconds(3)));
        assertEquals(0, quota.usage().reservedBytes());
        assertEquals(50, quota.usage().confirmedBytes());
    }

    @Test
    void ac02ConcurrentReservationsNeverExceedQuota() throws Exception {
        QuotaAccount quota = account(100, 50);
        int workers = 12;
        ExecutorService pool = Executors.newFixedThreadPool(workers);
        CountDownLatch ready = new CountDownLatch(workers);
        CountDownLatch start = new CountDownLatch(1);
        AtomicInteger accepted = new AtomicInteger();
        AtomicInteger rejected = new AtomicInteger();
        try {
            for (int i = 0; i < workers; i++) {
                final String key = "concurrent-" + i;
                pool.submit(() -> {
                    ready.countDown();
                    try {
                        start.await(5, TimeUnit.SECONDS);
                        quota.reserve(key, 40, "text/plain", T0, Duration.ofSeconds(30));
                        accepted.incrementAndGet();
                    } catch (QuotaException error) {
                        if ("QUOTA_EXCEEDED".equals(error.reason())) rejected.incrementAndGet();
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                    }
                });
            }
            assertTrue(ready.await(5, TimeUnit.SECONDS));
            start.countDown();
            pool.shutdown();
            assertTrue(pool.awaitTermination(10, TimeUnit.SECONDS));
        } finally {
            pool.shutdownNow();
        }
        assertEquals(2, accepted.get());
        assertEquals(10, rejected.get());
        assertEquals(80, quota.usage().reservedBytes());
        assertTrue(quota.usage().reservedBytes() <= quota.usage().quotaBytes());
    }
}
