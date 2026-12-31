package hh.jobs.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.jobs.domain.Job.JobException;
import hh.jobs.domain.Job.Lease;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class JobTest {
    private static final Instant T0=Instant.parse("2027-01-01T00:00:00Z");
    private Job kernel;
    @BeforeEach void setUp(){ kernel=new Job(); kernel.registerHandler("sync","sync:run"); }
    private static void assertReason(String expected, Runnable call){ try{ call.run(); }catch(JobException e){ assertEquals(expected,e.reason()); return; } throw new AssertionError("expected "+expected); }
    @Test void ac01TwoInstancesCompeteOnceAndLeaseExpiryRecoveryTracksAttempts(){
        String id=kernel.submit("T1","sync",3);
        Lease a=kernel.claim("T1","workerA",Set.of("sync:run"),T0,Duration.ofSeconds(10));
        assertNotNull(a);
        assertNull(kernel.claim("T1","workerB",Set.of("sync:run"),T0.plusSeconds(1),Duration.ofSeconds(10)));
        assertTrue(kernel.complete(a,"result-A",T0.plusSeconds(2)));
        assertReason("STALE_LEASE",()->kernel.complete(a,"result-again",T0.plusSeconds(3)));
        assertEquals("result-A",kernel.view(id).result());
        String id2=kernel.submit("T1","sync",3);
        Lease leaseA=kernel.claim("T1","workerA",Set.of("sync:run"),T0,Duration.ofSeconds(5));
        Lease leaseB=kernel.claim("T1","workerB",Set.of("sync:run"),T0.plusSeconds(6),Duration.ofSeconds(5));
        assertNotNull(leaseB); assertEquals(leaseA.jobId(),leaseB.jobId()); assertEquals(2,leaseB.attempt()); assertEquals(2,kernel.view(id2).attempts());
        assertTrue(kernel.complete(leaseB,"result-B",T0.plusSeconds(7)));
        assertEquals(1,kernel.list("T1").stream().filter(j->j.id().equals(id2)&&"SUCCEEDED".equals(j.status())).count());
    }
    @Test void ac02UnknownHandlerCrossTenantUnauthorizedCancelAndRetryExhaustedTerminal(){
        assertReason("UNKNOWN_HANDLER",()->kernel.submit("T1","unknown",3));
        String id=kernel.submit("T1","sync",2);
        assertReason("CROSS_TENANT_JOB",()->kernel.cancel("T2","admin",id));
        assertReason("FORBIDDEN_CANCEL",()->kernel.cancel("T1","member",id));
        assertReason("MISSING_CAPABILITY",()->kernel.claim("T1","workerA",Set.of("other"),T0,Duration.ofSeconds(10)));
        Lease l1=kernel.claim("T1","workerA",Set.of("sync:run"),T0,Duration.ofSeconds(10));
        assertTrue(kernel.fail(l1,"boom",T0.plusSeconds(1)));
        assertEquals("QUEUED",kernel.view(id).status());
        Lease l2=kernel.claim("T1","workerA",Set.of("sync:run"),T0.plusSeconds(2),Duration.ofSeconds(10));
        assertTrue(kernel.fail(l2,"boom",T0.plusSeconds(3)));
        assertEquals("FAILED",kernel.view(id).status()); assertEquals(2,kernel.view(id).attempts());
        assertNull(kernel.claim("T1","workerA",Set.of("sync:run"),T0.plusSeconds(4),Duration.ofSeconds(10)));
    }
    @Test void ac03V3B04StaleGenerationCannotRenewCommitOrOverwriteAndTenantPauseStopsClaimAndSideEffects(){
        String id=kernel.submit("T1","sync",3);
        Lease a=kernel.claim("T1","workerA",Set.of("sync:run"),T0,Duration.ofSeconds(5));
        Lease b=kernel.claim("T1","workerB",Set.of("sync:run"),T0.plusSeconds(6),Duration.ofSeconds(5));
        assertNotNull(b);
        assertReason("STALE_LEASE",()->kernel.renew(a,T0.plusSeconds(7),Duration.ofSeconds(5)));
        assertReason("STALE_LEASE",()->kernel.complete(a,"stale-result",T0.plusSeconds(7)));
        assertTrue(kernel.complete(b,"B-result",T0.plusSeconds(7)));
        assertEquals("B-result",kernel.view(id).result());
        assertReason("STALE_LEASE",()->kernel.complete(a,"stale-overwrite",T0.plusSeconds(8)));
        assertEquals("B-result",kernel.view(id).result());
        String id2=kernel.submit("T1","sync",3);
        kernel.pauseTenant("T1");
        assertReason("TENANT_PAUSED",()->kernel.claim("T1","workerA",Set.of("sync:run"),T0,Duration.ofSeconds(5)));
        assertReason("TENANT_PAUSED",()->kernel.claim("T1","workerA",Set.of("sync:run"),T0.minusSeconds(20),Duration.ofSeconds(30)));
        kernel.resumeTenant("T1");
        Lease d=kernel.claim("T1","workerA",Set.of("sync:run"),T0,Duration.ofSeconds(5));
        assertNotNull(d);
        kernel.pauseTenant("T1");
        assertReason("TENANT_PAUSED",()->kernel.externalSideEffect("T1",d,T0.plusSeconds(1)));
        kernel.resumeTenant("T1");
        kernel.externalSideEffect("T1",d,T0.plusSeconds(1));
        assertNotNull(kernel.view(id2));
    }
    @Test void ac04TwoWorkersClaimBatchNoDuplicateExpiredHolderZeroAndMissingCapabilityNoLockfree(){
        String id1=kernel.submit("T1","sync",3); String id2=kernel.submit("T1","sync",3);
        assertReason("MISSING_CAPABILITY",()->kernel.claim("T1","workerA",Set.of(),T0,Duration.ofSeconds(5)));
        Lease w1=kernel.claim("T1","workerA",Set.of("sync:run"),T0,Duration.ofSeconds(5));
        Lease w2=kernel.claim("T1","workerB",Set.of("sync:run"),T0,Duration.ofSeconds(5));
        assertNotNull(w1); assertNotNull(w2); assertNotEquals(w1.jobId(),w2.jobId());
        assertEquals(Set.of(id1,id2),Set.of(w1.jobId(),w2.jobId()));
        // 过期持有者提交零行
        assertReason("STALE_LEASE",()->kernel.complete(w1,"late",T0.plusSeconds(6)));
        assertEquals("RUNNING",kernel.view(w1.jobId()).status());
        assertReason("STALE_LEASE",()->kernel.complete(w2,"late",T0.plusSeconds(6)));
        assertEquals("RUNNING",kernel.view(w2.jobId()).status());
        // 无能力无法接管
        assertReason("MISSING_CAPABILITY",()->kernel.claim("T1","workerC",Set.of("wrong"),T0.plusSeconds(7),Duration.ofSeconds(5)));
        assertNotNull(kernel.claim("T1","workerC",Set.of("sync:run"),T0.plusSeconds(7),Duration.ofSeconds(5)));
    }
}
