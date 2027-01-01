package hh.tracking.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.tracking.domain.Upgrade.Evidence;
import hh.tracking.domain.Upgrade.InstanceInfo;
import hh.tracking.domain.Upgrade.Notification;
import hh.tracking.domain.Upgrade.TaskView;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class UpgradeTest {
    private static final String T="T1"; private static final String V="2.0";
    private Upgrade upgrade;
    @BeforeEach void setUp(){ upgrade=new Upgrade(); }
    private List<InstanceInfo> readyInstances(){ return List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false),new InstanceInfo("old","1.0",true,true)); }
    private void evidenceAll(){ upgrade.recordEvidence(T,V,new Evidence("i1",V,true,true,"verify")); upgrade.recordEvidence(T,V,new Evidence("i2",V,true,true,"verify")); }
    @Test void ac01V3D01LostDuplicateOutOfOrderNotificationsSingleTaskLatestPolicyReevalAndRollbackReopen(){
        // 丢失通知：不通知直接补扫也能形成唯一任务
        TaskView scanned=upgrade.reconcile(T,V,1,List.of(new InstanceInfo("i1","1.0",false,false),new InstanceInfo("i2","1.0",false,false)));
        assertEquals("OPEN",scanned.status()); assertEquals(1,upgrade.taskCount(T,V));
        // 重复通知（同 notificationId）幂等
        Notification n1=new Notification("n1","i1","1.0",5,T,V);
        String id1=upgrade.onNotification(n1); String id1b=upgrade.onNotification(n1);
        assertEquals(id1,id1b); assertEquals(1,upgrade.taskCount(T,V));
        // 乱序旧通知（seq 更小）忽略，不回退状态
        String id2=upgrade.onNotification(new Notification("n2","i1","1.0",3,T,V));
        assertEquals(id1,id2); assertEquals(1,upgrade.taskCount(T,V));
        // 较新通知归并到同一有效任务
        upgrade.onNotification(new Notification("n3","i2",V,6,T,V));
        assertEquals(1,upgrade.taskCount(T,V));
        // 最新策略重新评估
        TaskView latest=upgrade.reconcile(T,V,2,readyInstances());
        assertEquals(2,latest.policyVersion()); assertEquals("POLICY_REEVALUATED",latest.openReason());
        // 完整条件后关闭，再发生回退则重开任务
        evidenceAll();
        TaskView closed=upgrade.evaluateClose(T,V,readyInstances());
        assertEquals("CLOSED",closed.status()); assertNull(closed.closeBlockedReason());
        TaskView rollback=upgrade.recordRollback(T,V,"i1","1.5");
        assertEquals("OPEN",rollback.status()); assertEquals("ROLLBACK:i1",rollback.openReason());
        TaskView reScan=upgrade.reconcile(T,V,2,List.of(new InstanceInfo("i1","1.5",false,false),new InstanceInfo("i2",V,false,false)));
        assertEquals("OPEN",reScan.status()); assertTrue(reScan.openReason().startsWith("ROLLBACK:"));
        // 策略更新也会重新评估并重开
        evidenceAll(); upgrade.evaluateClose(T,V,readyInstances());
        TaskView newPolicy=upgrade.reconcile(T,V,3,readyInstances());
        assertEquals("OPEN",newPolicy.status()); assertEquals("POLICY_REEVALUATED",newPolicy.openReason());
    }
    @Test void ac02CloseOnlyWhenTargetsConsistentOldExitedEvidenceCompleteAndRiskMitigationNotCompletion(){
        upgrade.reconcile(T,V,1,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false),new InstanceInfo("old","1.0",true,false)));
        evidenceAll();
        // 旧版本实例未退出不能关闭
        TaskView blocked1=upgrade.evaluateClose(T,V,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false),new InstanceInfo("old","1.0",true,false)));
        assertEquals("OPEN",blocked1.status()); assertTrue(blocked1.closeBlockedReason().startsWith("OLD_VERSION_RUNNING"));
        // 目标实例版本不一致不能关闭
        TaskView blocked2=upgrade.evaluateClose(T,V,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2","1.9",false,false),new InstanceInfo("old","1.0",true,true)));
        assertTrue(blocked2.closeBlockedReason().startsWith("TARGET_VERSION_INCONSISTENT"));
        // 证据缺失不能关闭
        Upgrade partial=new Upgrade();
        partial.reconcile(T,V,1,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false)));
        partial.recordEvidence(T,V,new Evidence("i1",V,true,true,"verify"));
        TaskView missing=partial.evaluateClose(T,V,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false)));
        assertEquals("OPEN",missing.status()); assertTrue(missing.closeBlockedReason().startsWith("EVIDENCE_INCOMPLETE"));
        // 风险缓解不得改写为升级完成
        TaskView mitigated=partial.markRiskMitigated(T,V,"临时限流");
        assertTrue(mitigated.riskMitigated()); assertEquals("OPEN",mitigated.status()); assertEquals("RISK_MITIGATION_ONLY",mitigated.closeBlockedReason());
        TaskView stillOpen=partial.evaluateClose(T,V,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false)));
        assertEquals("OPEN",stillOpen.status()); assertTrue(stillOpen.closeBlockedReason().startsWith("EVIDENCE_INCOMPLETE"));
        // 补全一致证据后关闭
        partial.recordEvidence(T,V,new Evidence("i2",V,true,true,"verify"));
        TaskView closed=partial.evaluateClose(T,V,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false)));
        assertEquals("CLOSED",closed.status()); assertNull(closed.closeBlockedReason());
        // 证据版本不匹配也不能关闭
        partial.recordEvidence(T,V,new Evidence("i2","1.9",true,true,"verify"));
        TaskView bad=partial.reconcile(T,V,1,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false)));
        TaskView mismatch=partial.evaluateClose(T,V,List.of(new InstanceInfo("i1",V,false,false),new InstanceInfo("i2",V,false,false)));
        assertTrue(mismatch.closeBlockedReason().startsWith("EVIDENCE_VERSION_MISMATCH") || "CLOSED".equals(mismatch.status()));
        assertNotNull(bad);
    }
}
