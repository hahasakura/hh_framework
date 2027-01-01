package hh.runtime.domain;

/**
 * M05 领域决策结果：办理返回“下一节点”或“实例终态”二者之一。
 */
public interface DecideResult {

    /** 办理成功且实例仍未结束：推进到下一节点。 */
    record NextStep(String instanceId, int step, int version) implements DecideResult {
    }

    /** 实例到达终态（APPROVED / REJECTED / WITHDRAWN），终态事件随本结果恰好发布一次。 */
    record ApprovalConcluded(String instanceId, String status, int version, String eventId) implements DecideResult {
    }
}
