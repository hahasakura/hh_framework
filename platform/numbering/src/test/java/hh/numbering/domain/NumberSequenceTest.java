package hh.numbering.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.numbering.domain.NumberSequence.Numbered;
import hh.numbering.domain.NumberSequence.NumberingException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

class NumberSequenceTest {
    private static void assertReason(String expected, Runnable call){ try{ call.run(); }catch(NumberingException e){ assertEquals(expected,e.reason()); return; } throw new AssertionError("expected "+expected); }
    @Test void ac01FixedClockPeriodResetHundredConcurrentUniqueAndSameKeyRetrySameResult() throws Exception {
        AtomicReference<Instant> now=new AtomicReference<>(Instant.parse("2027-01-15T00:00:00Z"));
        NumberSequence seq=new NumberSequence(now::get);
        seq.configure("T1","INV",1000);
        Numbered first=seq.issue("T1","INV","k-1","amount=10");
        Numbered retry=seq.issue("T1","INV","k-1","amount=10");
        assertEquals(first,retry); assertEquals(1,seq.current("T1","INV"));
        ExecutorService pool=Executors.newFixedThreadPool(16);
        Set<String> numbers=ConcurrentHashMap.newKeySet();
        List<Future<Numbered>> futures=new ArrayList<>();
        for(int i=0;i<100;i++){ final int n=i; futures.add(pool.submit(()->seq.issue("T1","INV","con-"+n,"v="+n))); }
        for(Future<Numbered> f:futures){ numbers.add(f.get().number()); }
        pool.shutdown();
        assertEquals(100,numbers.size());
        assertEquals(101,seq.current("T1","INV"));
        // 跨期重置：进入下一月后序号从 1 重新开始
        now.set(Instant.parse("2027-02-01T00:00:00Z"));
        Numbered nextPeriod=seq.issue("T1","INV","k-next","amount=10");
        assertEquals(1,nextPeriod.sequence()); assertTrue(nextPeriod.number().contains("-202702-"));
        assertTrue(nextPeriod.number().endsWith("000001"));
    }
    @Test void ac02ExhaustedSameKeyDifferentParamsRejectedAndOtherTenantNotConsumed() {
        AtomicReference<Instant> now=new AtomicReference<>(Instant.parse("2027-01-15T00:00:00Z"));
        NumberSequence seq=new NumberSequence(now::get);
        seq.configure("T1","INV",3);
        seq.configure("T2","INV",3);
        Numbered t1a=seq.issue("T1","INV","k-a","x=1");
        Numbered t2a=seq.issue("T2","INV","k-a","x=1");
        assertEquals(1,t1a.sequence()); assertEquals(1,t2a.sequence());
        // 同键异参拒绝且不改变序列
        assertReason("IDEMPOTENCY_CONFLICT",()->seq.issue("T1","INV","k-a","x=2"));
        assertEquals(1,seq.current("T1","INV"));
        assertEquals(2,seq.issue("T1","INV","k-b","x=1").sequence());
        assertEquals(3,seq.issue("T1","INV","k-c","x=1").sequence());
        // 序列耗尽拒绝且不改变既有结果
        assertReason("SEQUENCE_EXHAUSTED",()->seq.issue("T1","INV","k-d","x=1"));
        assertEquals(3,seq.current("T1","INV"));
        // 另一租户同编码不消耗本租户序列
        assertEquals(2,seq.issue("T2","INV","k-b","x=1").sequence());
        assertEquals(3,seq.issue("T2","INV","k-c","x=1").sequence());
        assertEquals(3,seq.current("T1","INV"));
    }
}
