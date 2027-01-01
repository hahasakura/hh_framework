package hh.runtime.domain;

import java.util.List;

/**
 * M05 值对象：当前节点的办理资格规则。申请人本人办理视为自审，未登记在审批人名单中的主体无权代办。
 */
public record ActorRule(String applicantId, List<String> approverUserIds) {
    public ActorRule {
        approverUserIds = approverUserIds == null ? List.of() : List.copyOf(approverUserIds);
    }

    /** 是否登记为当前节点审批人（代替他人处理的前置判定）。 */
    public boolean isApprover(String actorId) {
        return approverUserIds.contains(actorId);
    }

    /** 自审：申请人办理本人发起的实例，一律拒绝。 */
    public boolean isSelfReview(String actorId) {
        return actorId != null && actorId.equals(applicantId);
    }
}
