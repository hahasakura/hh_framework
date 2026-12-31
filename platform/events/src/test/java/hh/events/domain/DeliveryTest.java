package hh.events.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.events.domain.Delivery.DeliveryException;
import hh.events.domain.Delivery.ExternalChannel;
import hh.events.domain.Delivery.Lease;
import java.time.Duration;
import java.time.Instant;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class DeliveryTest {
    private static final Instant T0=Instant.parse("2027-01-01T00:00:00Z");
    private static final Set<String> CAP=Set.of("outbox:lock");
    private Delivery delivery;
    @BeforeEach void setUp(){ delivery=new Delivery(1,"outbox:lock"); }
    private static void assertReason(String expected, Runnable call){ try{ call.run(); }catch(DeliveryException e){ assertEquals(expected,e.reason()); return; } throw new AssertionError("expected "+expected); }
    private String committed(String tx,String payload){ delivery.beginTx(tx); String id=delivery.append(tx,"order.created",payload,1); delivery.commitTx(tx); return id; }
    @Test void ac01CommittedOnlyVisibleCrashAfterSendRedeliveryConsumerOnce(){
        delivery.beginTx("tx1"); String id=delivery.append("tx1","order.created","p1",1);
        assertFalse(delivery.isVisible(id));
        assertNull(delivery.claim("w1",CAP,T0,Duration.ofSeconds(5)));
        delivery.commitTx("tx1"); assertTrue(delivery.isVisible(id));
        Lease l1=delivery.claim("w1",CAP,T0.plusSeconds(1),Duration.ofSeconds(5));
        assertNotNull(l1);
        ExternalChannel ch=new ExternalChannel(true);
        assertEquals("SENT",delivery.send(l1,ch,T0.plusSeconds(2)).state());
        // 模拟确认前中断：租约过期后重派，同事件消费者仅一次业务效果
        Lease l2=delivery.claim("w2",CAP,T0.plusSeconds(7),Duration.ofSeconds(5));
        assertNotNull(l2); assertEquals(id,l2.eventId()); assertEquals(2,l2.generation());
        assertEquals("SENT",delivery.send(l2,ch,T0.plusSeconds(8)).state());
        assertTrue(delivery.confirm(l2,"receipt-1",T0.plusSeconds(9)));
        assertTrue(delivery.applyBusinessEffect("consumerA",id));
        assertFalse(delivery.applyBusinessEffect("consumerA",id));
        assertEquals(1,ch.businessEffects().size());
        assertEquals("DELIVERED",delivery.view(id).status());
    }
    @Test void ac02RollbackNoOutboundUnknownVersionQuarantinedDuplicateNoReexecute(){
        delivery.beginTx("txr"); String rolled=delivery.append("txr","order.created","p",1); delivery.rollbackTx("txr");
        assertFalse(delivery.isVisible(rolled)); assertNull(delivery.claim("w1",CAP,T0,Duration.ofSeconds(5)));
        delivery.beginTx("txv"); String unknown=delivery.append("txv","order.created","p",99); delivery.commitTx("txv");
        assertTrue(delivery.isVisible(unknown)); assertEquals("QUARANTINED_UNKNOWN_VERSION",delivery.view(unknown).status());
        String id=committed("tx2","p2");
        Lease l=delivery.claim("w1",CAP,T0,Duration.ofSeconds(5));
        assertNotNull(l); ExternalChannel ch=new ExternalChannel(true);
        delivery.send(l,ch,T0.plusSeconds(1)); delivery.confirm(l,"r",T0.plusSeconds(2));
        assertTrue(delivery.applyBusinessEffect("consumerA",id));
        // 重复投递（重新投放后）不再次执行业务操作
        delivery.applyBusinessEffect("consumerA",id);
        assertFalse(delivery.applyBusinessEffect("consumerA",id));
        assertEquals(1,ch.businessEffects().size());
    }
    @Test void ac03StaleGenerationCannotConfirmNextRoundAndNoDedupChannelWithoutReceiptReconcileNotResend(){
        String id=committed("tx3","p3");
        Lease old=delivery.claim("w1",CAP,T0,Duration.ofSeconds(5));
        Lease next=delivery.claim("w2",CAP,T0.plusSeconds(6),Duration.ofSeconds(10));
        assertNotNull(next); assertEquals(2,next.generation());
        assertReason("STALE_GENERATION",()->delivery.confirm(old,"late-receipt",T0.plusSeconds(7)));
        assertEquals("IN_FLIGHT",delivery.view(id).status());
        // 无法去重渠道缺少回执：先核对不盲目补发
        ExternalChannel noDedup=new ExternalChannel(false);
        assertEquals("RECONCILE_REQUIRED",delivery.send(next,noDedup,T0.plusSeconds(8)).state());
        assertEquals(0,noDedup.deliveries().size());
        assertReason("RECONCILE_REQUIRED",()->delivery.reconcileAndConfirm(next,noDedup,T0.plusSeconds(9)));
        noDedup.putReceipt(id,"external-receipt");
        assertEquals("SENT",delivery.send(next,noDedup,T0.plusSeconds(10)).state());
        assertTrue(delivery.reconcileAndConfirm(next,noDedup,T0.plusSeconds(11)));
        assertEquals(1,noDedup.businessEffects().size());
    }
    @Test void ac04ConcurrentScanClaimExpiryRedispatchNoDuplicateUncommittedInvisibleAndMissingLockCapability(){
        String id1=committed("txa","p1"); String id2=committed("txb","p2");
        delivery.beginTx("txu"); String uncommitted=delivery.append("txu","order.created","p3",1);
        assertReason("MISSING_LOCK_CAPABILITY",()->delivery.claim("w1",Set.of("other"),T0,Duration.ofSeconds(5)));
        Lease l1=delivery.claim("w1",CAP,T0,Duration.ofSeconds(5));
        Lease l2=delivery.claim("w2",CAP,T0,Duration.ofSeconds(5));
        assertNotNull(l1); assertNotNull(l2); assertNotEquals(l1.eventId(),l2.eventId());
        assertEquals(Set.of(id1,id2),Set.of(l1.eventId(),l2.eventId()));
        assertNull(delivery.claim("w3",CAP,T0.plusSeconds(1),Duration.ofSeconds(5)));
        ExternalChannel ch=new ExternalChannel(true);
        delivery.send(l1,ch,T0.plusSeconds(2));
        assertReason("STALE_GENERATION",()->delivery.confirm(l1,"late",T0.plusSeconds(6)));
        Lease retry=delivery.claim("w3",CAP,T0.plusSeconds(6),Duration.ofSeconds(5));
        assertNotNull(retry); assertEquals(l1.eventId(),retry.eventId()); assertEquals(2,retry.generation());
        delivery.send(retry,ch,T0.plusSeconds(7)); assertTrue(delivery.confirm(retry,"r2",T0.plusSeconds(8)));
        assertTrue(delivery.applyBusinessEffect("consumerA",retry.eventId()));
        assertFalse(delivery.applyBusinessEffect("consumerA",retry.eventId()));
        assertEquals(1,ch.businessEffects().stream().filter(x->x.equals(retry.eventId())).count());
        assertFalse(delivery.isVisible(uncommitted));
    }
}
