package hh.compatibility.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.compatibility.domain.CompatibilityRule.BatchDecision;
import hh.compatibility.domain.CompatibilityRule.Candidate;
import hh.compatibility.domain.CompatibilityRule.Decision;
import hh.compatibility.domain.CompatibilityRule.DeadlineException;
import hh.compatibility.domain.CompatibilityRule.PolicySnapshot;
import hh.compatibility.domain.CompatibilityRule.Rule;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class CompatibilityRuleTest {
    private static final Instant T0=Instant.parse("2027-01-01T00:00:00Z");
    private static final Instant DEADLINE=T0.plus(Duration.ofHours(1));
    private CompatibilityRule ruleCenter;
    @BeforeEach void setUp(){
        ruleCenter=new CompatibilityRule();
        ruleCenter.registerRule(new Rule("r-export","report-export",DEADLINE,true));
        ruleCenter.registerKnownCombination("1.0","report-export");
        ruleCenter.registerKnownCombination("1.0","basic");
    }
    private static Candidate c(String id,String cap,boolean affected,boolean fixed,DeadlineException ex){
        return new Candidate(id,"1.0",cap,affected,fixed,ex);
    }
    @Test void ac01Test079Ac01FixedClockSameSdkOnlyBUsesAffectedAfterDeadlineFixedPackagePublishes(){
        // 期限前两端均可发布
        assertTrue(ruleCenter.evaluate(c("A","basic",false,false,null),T0.plus(Duration.ofMinutes(10))).allowed());
        assertTrue(ruleCenter.evaluate(c("B","report-export",true,false,null),T0.plus(Duration.ofMinutes(10))).allowed());
        Instant after=DEADLINE.plusSeconds(60);
        // 期限后 A（未使用受影响能力）仍可发布
        Decision a=ruleCenter.evaluate(c("A","basic",false,false,null),after);
        assertTrue(a.allowed()); assertEquals("UNAFFECTED_ALLOWED",a.reason());
        // B 使用受影响能力被拒
        Decision b=ruleCenter.evaluate(c("B","report-export",true,false,null),after);
        assertFalse(b.allowed()); assertEquals("AFFECTED_CAPABILITY_REJECTED",b.reason());
        // B 的修复包可发布
        Decision fix=ruleCenter.evaluate(c("B-fix","report-export",true,true,null),after);
        assertTrue(fix.allowed()); assertEquals("FIX_PACKAGE_ALLOWED",fix.reason());
        // 混合批次部分升级保留灰度状态
        BatchDecision batch=ruleCenter.evaluateBatch(List.of(
                c("A","basic",false,false,null), c("B","report-export",true,false,null), c("B-fix","report-export",true,true,null)),after);
        assertEquals("PARTIAL_UPGRADE_GRAYSCALE_KEPT",batch.status());
        assertEquals(List.of("A","B-fix"),batch.grayscaleKept());
        assertEquals(List.of("B"),batch.blocked());
        assertEquals(List.of("B-fix"),batch.fixedAllowed());
    }
    @Test void ac02Test079Ac02ExpiredExceptionUnknownCombinationRejectedRuleUnavailablePausesRegularButAuthIndependent(){
        Instant after=DEADLINE.plusSeconds(60);
        // 过期例外不得放行
        DeadlineException expired=new DeadlineException("B-ex",DEADLINE.plusSeconds(30),true);
        Decision ex=ruleCenter.evaluate(c("B-ex","report-export",true,false,expired),after);
        assertFalse(ex.allowed()); assertEquals("EXPIRED_EXCEPTION",ex.reason());
        // 未过期例外在期限内有效并保留灰度
        DeadlineException valid=new DeadlineException("B-ex2",after.plusSeconds(60),true);
        Decision ex2=ruleCenter.evaluate(c("B-ex2","report-export",true,false,valid),after);
        assertTrue(ex2.allowed()); assertEquals("VALID_EXCEPTION",ex2.reason());
        // 未知组合不得放行
        Decision unknown=ruleCenter.evaluate(new Candidate("U","9.9","report-export",false,true,null),after);
        assertFalse(unknown.allowed()); assertEquals("UNKNOWN_COMBINATION",unknown.reason());
        Decision unknownCap=ruleCenter.evaluate(new Candidate("U2","1.0","new-cap",false,false,null),after);
        assertFalse(unknownCap.allowed()); assertEquals("UNKNOWN_COMBINATION",unknownCap.reason());
        // 规则不可用且无有效快照：暂停常规发布，但已有正常授权业务不依赖版本中心
        ruleCenter.markRuleAvailable("r-export",false);
        Decision paused=ruleCenter.evaluate(c("B3","report-export",true,false,null),after);
        assertEquals(CompatibilityRule.Outcome.PAUSED,paused.outcome());
        assertEquals("PAUSED_NO_POLICY_SNAPSHOT",paused.reason());
        assertTrue(paused.regularReleasePaused());
        assertTrue(ruleCenter.normalAuthorizationAvailable());
        // 有效策略快照可继续判定（快照来源）
        ruleCenter.publishPolicySnapshot(new PolicySnapshot("snap-1",
                Map.of("r-export",new Rule("r-export","report-export",DEADLINE,true)),
                Set.of("1.0|report-export","1.0|basic"),after.plusSeconds(300)));
        Decision snap=ruleCenter.evaluate(c("B4","report-export",true,false,null),after);
        assertFalse(snap.allowed()); assertEquals("AFFECTED_CAPABILITY_REJECTED",snap.reason()); assertEquals("POLICY_SNAPSHOT",snap.ruleSource());
        assertTrue(ruleCenter.evaluate(c("A","basic",false,false,null),after).allowed());
        // 快照过期后再次暂停
        ruleCenter.publishPolicySnapshot(new PolicySnapshot("snap-expired",
                Map.of("r-export",new Rule("r-export","report-export",DEADLINE,true)),
                Set.of("1.0|report-export"),after.minusSeconds(1)));
        Decision expiredSnap=ruleCenter.evaluate(c("B5","report-export",true,false,null),after);
        assertEquals(CompatibilityRule.Outcome.PAUSED,expiredSnap.outcome());
    }
}
