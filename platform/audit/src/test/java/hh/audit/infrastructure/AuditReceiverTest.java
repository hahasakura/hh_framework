package hh.audit.infrastructure;

import static org.junit.jupiter.api.Assertions.*;
import hh.audit.infrastructure.AuditReceiver.*;
import hh.audit.infrastructure.AuditReceiver.Record;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.function.Executable;

class AuditReceiverTest {
    private AuditReceiver audit;
    @BeforeEach void setUp() throws Exception { audit=new AuditReceiver(); audit.claimTenant("T1"); audit.registerField("objectId"); audit.registerField("reason"); }
    private static void assertReason(String expected, Executable call){ try{ call.execute(); }catch(AuditException e){ assertEquals(expected,e.reason()); return; }catch(Throwable t){ throw new AssertionError(t); } throw new AssertionError("expected "+expected); }
    @Test void ac01RequestLocatesSuccessOnceFailedSeparateRedeliveryIdempotentNoSecret() throws Exception {
        Record r=audit.onTxCompleted(new Tx("tx1","T1",true),"req-1","m1","doc.update",Map.of("objectId","doc1"));
        assertEquals("SUCCESS",r.outcome()); assertEquals("req-1",r.requestId()); assertEquals(1,audit.successes().size());
        assertTrue(audit.isDelivered("tx:tx1")); assertEquals(1,audit.delivered().size());
        audit.receive(new Event("tx:tx1","T1","req-1","m1","doc.update","SUCCESS",Map.of("objectId","doc1")));
        assertEquals(1,audit.delivered().size());
        Record rejected=audit.recordAuthRejected("T1","req-2","m2","doc.read","TOKEN_EXPIRED");
        assertEquals("REJECTED",rejected.outcome()); assertEquals(1,audit.failures().size()); assertTrue(audit.successes().stream().noneMatch(x->x.eventId().equals(rejected.eventId())));
        Record redacted=audit.onTxCompleted(new Tx("tx2","T1",true),"req-3","m1","doc.update",Map.of("objectId","doc2","password","s3cr3tValue"));
        assertTrue(redacted.paramsJson().contains("doc2")); assertFalse(redacted.paramsJson().contains("s3cr3tValue")); assertFalse(audit.containsSecret(redacted.paramsJson()));
    }
    @Test void ac02RollbackNotSuccessCrossTenantAndSensitiveParamsRejected() throws Exception {
        assertNull(audit.onTxCompleted(new Tx("tx3","T1",false),"req-4","m1","doc.update",Map.of("objectId","doc1")));
        assertEquals(0,audit.successes().size()); assertEquals(1,audit.failures().size()); assertEquals("FAILED",audit.failures().get(0).outcome());
        assertReason("CROSS_TENANT_AUDIT",()->audit.onTxCompleted(new Tx("tx4","T2",true),"req-5","m1","doc.update",Map.of()));
        assertReason("CROSS_TENANT_AUDIT",()->audit.receive(new Event("evt-t2","T2","req-6","m1","doc.read","SUCCESS",Map.of())));
        assertReason("SENSITIVE_PARAM_REJECTED",()->audit.receive(new Event("evt-s","T1","req-7","m1","doc.read","SUCCESS",Map.of("reason","password=abc"))));
        assertEquals(0,audit.successes().size());
    }
    @Test void ac03OfflineReceiverCommittedLocalFactsTraceableRecoveryOnceAndUncommittedInvisible() throws Exception {
        audit.setReceiverAvailable(false);
        audit.onTxCompleted(new Tx("tx5","T1",true),"req-8","m1","doc.update",Map.of("objectId","doc1"));
        assertEquals(1,audit.successes().size()); assertEquals(1,audit.pendingCount()); assertFalse(audit.isDelivered("tx:tx5")); assertNotNull(audit.find("tx:tx5"));
        audit.receive(new Event("evt-off","T1","req-9","m1","doc.read","SUCCESS",Map.of("objectId","doc2")));
        assertEquals(2,audit.pendingCount());
        assertNull(audit.onTxCompleted(new Tx("tx6","T1",false),"req-10","m1","doc.update",Map.of())); assertEquals(1,audit.successes().size());
        audit.recordFailure("T1","req-10","m1","doc.update","DENIED",Map.of("objectId","doc1"));
        assertEquals(2,audit.failures().size());
        audit.setReceiverAvailable(true); assertEquals(2,audit.flush());
        assertTrue(audit.isDelivered("tx:tx5")); assertTrue(audit.isDelivered("evt-off")); assertEquals(0,audit.pendingCount());
        assertEquals(2,audit.delivered().size()); assertEquals(0,audit.flush());
    }
    @Test void ac04UnregisteredFieldBlockedAuthBodyNeverCollectedMalformedAndSecretScanZero() throws Exception {
        assertReason("UNREGISTERED_FIELD",()->audit.receive(new Event("evt-u","T1","req-11","m1","doc.read","SUCCESS",Map.of("unregistered","x"))));
        audit.recordFailure("T1","req-12","m1","auth","DENIED",Map.of("body","credential=s3cr3tValue","reason","bad"));
        Record f=audit.failures().get(0); assertFalse(f.paramsJson().contains("body")); assertFalse(f.paramsJson().contains("s3cr3tValue"));
        assertReason("MALFORMED_EVENT",()->audit.receive(new Event(null,"T1","req-13","m1","doc.read","SUCCESS",Map.of())));
        assertEquals(1,audit.malformedCount()); assertTrue(audit.successes().isEmpty());
        assertFalse(audit.containsSecret(f.paramsJson())); assertFalse(audit.delivered().stream().anyMatch(x->audit.containsSecret(x.paramsJson())));
    }
    @Test void ec332P10_01LocalFailureOfflineMalformedBacklogAndLogFailure() throws Exception {
        audit.setLocalLogAvailable(false);
        Record r=audit.receive(new Event("evt-log","T1","req-14","m1","doc.read","SUCCESS",Map.of("objectId","doc1")));
        assertFalse(r.delivered()); assertEquals(1,audit.pendingCount());
        audit.setLocalLogAvailable(true); assertEquals(1,audit.flush()); assertTrue(audit.isDelivered("evt-log"));
        audit.setReceiverAvailable(false);
        audit.receive(new Event("evt-a","T1","req-15","m1","doc.read","SUCCESS",Map.of()));
        audit.receive(new Event("evt-b","T1","req-16","m1","doc.read","SUCCESS",Map.of()));
        assertEquals(2,audit.pendingCount());
        audit.setReceiverAvailable(true); assertEquals(2,audit.flush()); assertEquals(0,audit.pendingCount());
        assertTrue(audit.isDelivered("evt-a")&&audit.isDelivered("evt-b"));
        assertReason("MALFORMED_EVENT",()->audit.receive(new Event("","T1","req-17","m1","doc.read","SUCCESS",Map.of())));
        assertTrue(audit.malformedCount()>=1);
    }
}
