package hh.approval.integration;

import static org.junit.jupiter.api.Assertions.*;
import hh.approval.integration.ApprovalWorkbench.LinkResult;
import hh.approval.integration.ApprovalWorkbench.Notification;
import hh.approval.integration.ApprovalWorkbench.NotificationKind;
import hh.approval.integration.ApprovalWorkbench.Status;
import hh.approval.integration.ApprovalWorkbench.Task;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class ApprovalWorkbenchTest {
    private ApprovalWorkbench wb;
    @BeforeEach void setUp(){ wb=new ApprovalWorkbench(); wb.grantAccess("approver","order-1"); wb.grantAccess("approver","order-2"); }
    @Test void ac01Test066Ac01ApprovalWorksWithoutMessagingThenEnableTodoResultAndReplayNoDuplicates(){
        // 先关闭消息模块独立完成审批
        wb.setMessagingEnabled(false);
        Task t1=wb.submit("t1","order-1","approver");
        assertEquals(Status.PENDING,t1.status());
        Task d1=wb.decide("t1","approver",true);
        assertEquals(Status.APPROVED,d1.status()); assertEquals(2,d1.version());
        assertTrue(wb.notifications().isEmpty());
        // 再启用消息模块：待办与结果通知正常
        wb.setMessagingEnabled(true);
        wb.submit("t2","order-2","approver");
        List<Notification> afterSubmit=wb.notifications();
        assertEquals(1,afterSubmit.size()); assertEquals(NotificationKind.TODO,afterSubmit.get(0).kind()); assertEquals("DELIVERED",afterSubmit.get(0).status());
        wb.decide("t2","approver",false);
        List<Notification> afterDecide=wb.notifications();
        assertEquals(2,afterDecide.size());
        Notification res=afterDecide.stream().filter(n->n.taskId().equals("t2")&&n.kind()==NotificationKind.RESULT).findFirst().orElseThrow();
        assertEquals("DELIVERED",res.status()); assertEquals(Status.REJECTED,wb.task("t2").status());
        // 重放不重复提醒
        assertEquals(0,wb.replayQueued());
        assertEquals(2,wb.notifications().size());
        assertFalse(wb.replayEvent("TODO:t2"));
        assertFalse(wb.replayEvent("RESULT:t2:REJECTED"));
        assertEquals(2,wb.deliveredCount());
    }
    @Test void ac02Test066Ac02NotificationUnavailableDoesNotRollbackAndLinkVerifiesCurrentAccess(){
        wb.setMessagingEnabled(true);
        wb.setNotificationAvailable(false);
        // 通知不可用时提交与审批仍提交成功，不回滚
        Task submitted=wb.submit("t3","order-1","approver");
        assertEquals(Status.PENDING,submitted.status());
        Task decided=wb.decide("t3","approver",true);
        assertEquals(Status.APPROVED,decided.status()); assertEquals(2,decided.version());
        assertEquals(Status.APPROVED,wb.task("t3").status());
        assertTrue(wb.queuedCount()>=1);
        assertTrue(wb.notifications().stream().allMatch(n->!"DELIVERED".equals(n.status())));
        // 恢复后重放一次送达且不重复
        wb.setNotificationAvailable(true);
        assertEquals(wb.queuedCount(),wb.replayQueued());
        assertEquals(0,wb.replayQueued());
        // 通知链接打开仍校验当前访问权：有权限通过
        LinkResult allowed=wb.openNotificationLink("RESULT:t3:APPROVED","approver");
        assertTrue(allowed.allowed()); assertEquals("ACCESS_GRANTED",allowed.reason());
        // 撤销访问权后同一链接被拒
        wb.revokeAccess("approver","order-1");
        LinkResult denied=wb.openNotificationLink("RESULT:t3:APPROVED","approver");
        assertFalse(denied.allowed()); assertEquals("ACCESS_DENIED",denied.reason());
        // 无权限的其他用户同样被拒
        assertFalse(wb.openNotificationLink("RESULT:t3:APPROVED","other").allowed());
        // 授权恢复后重新校验通过
        wb.grantAccess("approver","order-1");
        assertTrue(wb.openNotificationLink("RESULT:t3:APPROVED","approver").allowed());
    }
}
