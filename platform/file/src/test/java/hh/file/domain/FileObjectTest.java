package hh.file.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.file.domain.FileObject.Download;
import hh.file.domain.FileObject.FileException;
import hh.file.domain.FileObject.Store;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class FileObjectTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");
    private static final String T = "T1";
    private Store store;
    private FileObject file;
    @BeforeEach void setUp() { store = new Store(); file = new FileObject(store); }
    private static void assertReason(String expected, Runnable call) { try { call.run(); } catch (FileException e) { assertEquals(expected, e.reason()); return; } throw new AssertionError("expected " + expected); }
    private static byte[] bytes(String s) { return s.getBytes(StandardCharsets.UTF_8); }
    @Test void ac01UploadConfirmAuthorizedDownloadDigestSameRepeatConfirmAndCleanupOnlyExpiredUnbound() {
        String id = file.upload(T, "a.txt", bytes("hello-file"), 100, Duration.ofSeconds(10), T0);
        assertReason("NOT_CONFIRMED", () -> file.download(T, id, "r1", "tok", T0));
        assertReason("NOT_CONFIRMED", () -> file.bind(T, id, "r1", "org-a"));
        String digest = file.confirm(T, id, "m1", T0.plusSeconds(1));
        assertEquals(digest, file.confirm(T, id, "m1", T0.plusSeconds(2)));
        assertEquals(0, file.referenceCount(id));
        String token = file.bind(T, id, "r1", "org-a");
        assertEquals(1, file.referenceCount(id));
        assertEquals(digest, file.confirm(T, id, "m1", T0.plusSeconds(3)));
        assertEquals(1, file.referenceCount(id));
        Download d = file.download(T, id, "r1", token, T0.plusSeconds(4));
        assertEquals("hello-file", new String(d.content(), StandardCharsets.UTF_8));
        assertEquals(digest, d.sha256());
        String expired = file.upload(T, "b.txt", bytes("temp"), 100, Duration.ofSeconds(5), T0);
        assertEquals(0, file.cleanupExpired(T0.plusSeconds(4)));
        assertEquals(1, file.cleanupExpired(T0.plusSeconds(6)));
        assertEquals("CONFIRMED", file.status(id));
        assertReason("OBJECT_EXPIRED", () -> file.confirm(T, expired, "m1", T0.plusSeconds(7)));
    }
    @Test void ac02WrongTenantUnconfirmedTooLargeRevokedDirectLinkAndCleanupConfirmRace() {
        assertReason("FILE_TOO_LARGE", () -> file.upload(T, "big.bin", new byte[20], 10, Duration.ofSeconds(5), T0));
        String id = file.upload(T, "a.txt", bytes("abc"), 100, Duration.ofSeconds(5), T0);
        assertReason("WRONG_TENANT", () -> file.confirm("T2", id, "m1", T0));
        assertReason("WRONG_TENANT", () -> file.download("T2", id, "r1", "tok", T0));
        assertReason("NOT_CONFIRMED", () -> file.download(T, id, "r1", "tok", T0));
        assertReason("OBJECT_EXPIRED", () -> file.confirm(T, id, "m1", T0.plusSeconds(6)));
        assertEquals(1, file.cleanupExpired(T0.plusSeconds(7)));
        assertReason("OBJECT_EXPIRED", () -> file.confirm(T, id, "m1", T0.plusSeconds(8)));
        String id2 = file.upload(T, "c.txt", bytes("c"), 100, Duration.ofSeconds(60), T0);
        file.confirm(T, id2, "m1", T0.plusSeconds(1));
        String token = file.bind(T, id2, "r1", "org-a");
        file.revokeReference(T, id2, "r1");
        assertReason("REFERENCE_REVOKED", () -> file.download(T, id2, "r1", token, T0.plusSeconds(2)));
    }
    @Test void ac03V3B06SameObjectTwoScopedRefsRevokeOneImmediatelyOtherStillDownloads() {
        String id = file.upload(T, "report.pdf", bytes("report-content"), 1000, Duration.ofSeconds(60), T0);
        String digest = file.confirm(T, id, "m1", T0.plusSeconds(1));
        String tokenA = file.bind(T, id, "refA", "org-a");
        String tokenB = file.bind(T, id, "refB", "org-b");
        assertEquals(digest, file.download(T, id, "refA", tokenA, T0.plusSeconds(2)).sha256());
        assertEquals(digest, file.download(T, id, "refB", tokenB, T0.plusSeconds(2)).sha256());
        file.revokeReference(T, id, "refA");
        assertReason("REFERENCE_REVOKED", () -> file.download(T, id, "refA", tokenA, T0.plusSeconds(3)));
        assertEquals("report-content", new String(file.download(T, id, "refB", tokenB, T0.plusSeconds(3)).content(), StandardCharsets.UTF_8));
        assertReason("WRONG_TENANT", () -> file.download("T2", id, "refB", tokenB, T0.plusSeconds(3)));
    }
    @Test void ac04V3A11CrossReplicaRevocationImmediateAndAuthoritativeFailureDenied() {
        FileObject replicaA = new FileObject(store);
        FileObject replicaB = new FileObject(store);
        String id = replicaA.upload(T, "doc.bin", bytes("cross-replica"), 1000, Duration.ofSeconds(60), T0);
        replicaA.confirm(T, id, "m1", T0.plusSeconds(1));
        String token = replicaA.bind(T, id, "r1", "org-a");
        assertEquals("cross-replica", new String(replicaB.download(T, id, "r1", token, T0.plusSeconds(2)).content(), StandardCharsets.UTF_8));
        replicaA.revokeCommit(T);
        assertReason("REVOKED", () -> replicaB.download(T, id, "r1", token, T0.plusSeconds(3)));
        assertReason("REVOKED", () -> replicaA.download(T, id, "r1", token, T0.plusSeconds(3)));
        replicaB.setAuthoritative(T, false);
        assertReason("AUTHORITATIVE_UNAVAILABLE", () -> replicaB.download(T, id, "r1", token, T0.plusSeconds(4)));
    }
}
