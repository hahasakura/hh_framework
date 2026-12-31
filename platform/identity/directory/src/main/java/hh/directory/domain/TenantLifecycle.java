package hh.directory.domain;

/**
 * P03 BC-003 租户聚合（纯领域）：状态机、动作与配额值对象。
 *
 * <p>状态：PREPARING（准备/开通中）→ ACTIVE（激活）→ SUSPENDED（暂停）/ EXPIRED（到期）/ CLOSING（注销申请）
 * → ARCHIVED（归档）。暂停、到期、注销申请、归档均阻止新操作；恢复仅允许 SUSPENDED/EXPIRED → ACTIVE 且需重验资格；
 * 归档后不可再恢复（旧会话不恢复）。任何未定义迁移一律拒绝且不改变状态。
 */
public final class TenantLifecycle {
    private TenantLifecycle() {
    }

    public enum Status { PREPARING, ACTIVE, SUSPENDED, EXPIRED, CLOSING, ARCHIVED }

    public enum Action { CREATE, RETRY, ACTIVATE, SUSPEND, EXPIRE, RESTORE, CLOSE, ARCHIVE }

    /** 配额值对象：成员、组织与任职数量上限。 */
    public record Quota(int maxMembers, int maxOrgs, int maxAssignments) {
        public Quota {
            if (maxMembers < 0 || maxOrgs < 0 || maxAssignments < 0) {
                throw new Membership.RuleException(Membership.RuleCode.INVALID, "quota must be non-negative");
            }
        }

        public static Quota defaults() {
            return new Quota(50, 100, 500);
        }
    }

    /**
     * 计算动作后的状态；非法迁移抛 RuleException(INVALID_TRANSITION)。
     * CREATE 要求当前不存在（current 为 null）。
     */
    public static Status next(Status current, Action action) {
        if (action == null) {
            throw new Membership.RuleException(Membership.RuleCode.INVALID, "action required");
        }
        if (action == Action.CREATE) {
            if (current != null) {
                throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "tenant exists");
            }
            return Status.PREPARING;
        }
        if (current == null) {
            throw new Membership.RuleException(Membership.RuleCode.NOT_FOUND, "tenant not found");
        }
        return switch (action) {
            case RETRY -> {
                if (current == Status.PREPARING || current == Status.ACTIVE) {
                    yield current;
                }
                throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "retry not allowed");
            }
            case ACTIVATE -> {
                if (current != Status.PREPARING) {
                    throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "activate requires PREPARING");
                }
                yield Status.ACTIVE;
            }
            case SUSPEND -> {
                if (current != Status.ACTIVE) {
                    throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "suspend requires ACTIVE");
                }
                yield Status.SUSPENDED;
            }
            case EXPIRE -> {
                if (current != Status.ACTIVE && current != Status.SUSPENDED) {
                    throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "expire requires ACTIVE/SUSPENDED");
                }
                yield Status.EXPIRED;
            }
            case RESTORE -> {
                if (current != Status.SUSPENDED && current != Status.EXPIRED) {
                    throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "restore requires SUSPENDED/EXPIRED");
                }
                yield Status.ACTIVE;
            }
            case CLOSE -> {
                if (current != Status.ACTIVE && current != Status.SUSPENDED && current != Status.EXPIRED) {
                    throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "close not allowed");
                }
                yield Status.CLOSING;
            }
            case ARCHIVE -> {
                if (current != Status.CLOSING) {
                    throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "archive requires CLOSING");
                }
                yield Status.ARCHIVED;
            }
            default -> throw new Membership.RuleException(Membership.RuleCode.INVALID_TRANSITION, "unsupported action");
        };
    }

    /** 仅 ACTIVE 租户允许新的目录与成员操作；暂停、到期、注销申请、归档均阻断。 */
    public static boolean operational(Status status) {
        return status == Status.ACTIVE;
    }

    /** 新操作被阻断时返回阻断原因码，允许时返回 null。 */
    public static String blockReason(Status status) {
        return operational(status) ? null : "TENANT_" + status.name();
    }
}
