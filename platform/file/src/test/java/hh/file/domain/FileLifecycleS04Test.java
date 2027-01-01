package hh.file.domain;

import static org.junit.jupiter.api.Assertions.*;

import hh.file.domain.FileObject.CleanupCandidate;
import hh.file.domain.FileObject.FileException;
import hh.file.domain.FileObject.Store;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import org.junit.jupiter.api.Test;

class FileLifecycleS04Test {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (FileException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01TwoReferencesUnbindOneStillReadableLastUnbindAndExpiryThenPreviewOnlyCleanup() {
        FileObject file = new FileObject(new Store());
        byte[] bytes = "lifecycle-content".getBytes(StandardCharsets.UTF_8);
        String id = file.upload("T1", "report.txt", bytes, 1024, Duration.ofSeconds(10), T0);
        file.confirm("T1", id, "m1", T0.plusSeconds(1));
        String tokenA = file.bind("T1", id, "refA", "org-a");
        String tokenB = file.bind("T1", id, "refB", "org-b");
        assertEquals(2, file.activeReferenceCount(id));

        file.unbind("T1", id, "refA");
        assertEquals(1, file.activeReferenceCount(id));
        assertReason("REFERENCE_REVOKED", () -> file.download("T1", id, "refA", tokenA, T0.plusSeconds(2)));
        assertEquals("lifecycle-content",
                new String(file.download("T1", id, "refB", tokenB, T0.plusSeconds(2)).content(), StandardCharsets.UTF_8));

        // 仍有有效引用时即使到达过期时间也不可清理
        assertTrue(file.previewCleanup("T1", T0.plusSeconds(11)).isEmpty());
        file.unbind("T1", id, "refB");
        assertEquals(0, file.activeReferenceCount(id));
        assertTrue(file.previewCleanup("T1", T0.plusSeconds(9)).isEmpty());

        List<CleanupCandidate> preview = file.previewCleanup("T1", T0.plusSeconds(11));
        assertEquals(1, preview.size());
        assertEquals(id, preview.get(0).objectId());
        assertEquals(0, preview.get(0).activeReferences());
        // 预览只读不删除
        assertEquals("CONFIRMED", file.status(id));
        assertEquals(1, file.executeCleanup("T1", T0.plusSeconds(12)));
        assertReason("NOT_FOUND", () -> file.status(id));
    }

    @Test
    void v3b06SameObjectTwoRefsUnbindOneOtherStillReadableAndCleanupDoesNotDeleteOther() {
        FileObject file = new FileObject(new Store());
        String id = file.upload("T1", "dual.txt", "dual-ref".getBytes(StandardCharsets.UTF_8), 1024, Duration.ofSeconds(10), T0);
        file.confirm("T1", id, "m1", T0.plusSeconds(1));
        String tokenA = file.bind("T1", id, "refA", "org-a");
        String tokenB = file.bind("T1", id, "refB", "org-b");
        file.unbind("T1", id, "refA");
        assertReason("REFERENCE_REVOKED", () -> file.download("T1", id, "refA", tokenA, T0.plusSeconds(2)));
        assertEquals("dual-ref", new String(file.download("T1", id, "refB", tokenB, T0.plusSeconds(2)).content(), StandardCharsets.UTF_8));
        // 另一个合法引用仍有效时，过期后的清理预览不得误删对象
        assertTrue(file.previewCleanup("T1", T0.plusSeconds(20)).isEmpty());
        assertEquals(0, file.executeCleanup("T1", T0.plusSeconds(20)));
        assertEquals("CONFIRMED", file.status(id));
        assertEquals(1, file.activeReferenceCount(id));
    }

    @Test
    void ac02RevokedReferenceCannotAccessOldAddressAndOtherTenantCleanupIsolated() {
        FileObject file = new FileObject(new Store());
        String id = file.upload("T1", "private.bin", "secret".getBytes(StandardCharsets.UTF_8), 1024, Duration.ofSeconds(10), T0);
        file.confirm("T1", id, "m1", T0.plusSeconds(1));
        String token = file.bind("T1", id, "r1", "org-a");
        file.revokeReference("T1", id, "r1");
        assertReason("REFERENCE_REVOKED", () -> file.download("T1", id, "r1", token, T0.plusSeconds(2)));
        assertTrue(file.previewCleanup("T2", T0.plusSeconds(11)).isEmpty());
        assertEquals(0, file.executeCleanup("T2", T0.plusSeconds(11)));
        assertEquals("CONFIRMED", file.status(id));
    }
}
