package hh.runtime.domain;

import java.util.List;

/**
 * M05 值对象：固定发布版定义中的审批节点快照。序号从 1 开始，节点与审批人名单在实例发起时固化，
 * 定义后续发布新版本不影响已存在实例。
 */
public record Step(int number, String nodeId, List<String> approverUserIds) {
    public Step {
        if (number < 1 || nodeId == null || nodeId.isBlank()
                || approverUserIds == null || approverUserIds.isEmpty()) {
            throw new IllegalArgumentException("INVALID_STEP");
        }
        approverUserIds = List.copyOf(approverUserIds);
    }

    /** 节点办理规则：申请人不在名单即视为待判定，名单本身不自动通过。 */
    public ActorRule rule(String applicantId) {
        return new ActorRule(applicantId, approverUserIds);
    }
}
