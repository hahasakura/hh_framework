package hh.directory.domain;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.Objects;

/**
 * P03 BC-003 租户组织聚合根 Membership（纯领域，不依赖 JDBC/框架）。
 *
 * <p>入口不变量：成员标识由租户、池与主体确定性派生（不复制账号，客户端伪造标识无法匹配）；
 * 主职区间不重叠；成员停用后拒绝任何新任职；每次变更提升 lifecycle_ver 并返回新的不可变聚合。
 */
public final class Membership {
    private Membership() {
    }

    public enum RuleCode {
        INVALID, PRIMARY_OVERLAP, MEMBER_DISABLED, NOT_FOUND, CROSS_TENANT, CYCLE, VERSION_CONFLICT,
        INVALID_TRANSITION, QUOTA_EXCEEDED, FORGED_MEMBER, ASSIGNMENT_EXPIRED
    }

    public static final class RuleException extends RuntimeException {
        private final RuleCode code;

        public RuleException(RuleCode code, String message) {
            super(message);
            this.code = code;
        }

        public RuleCode code() {
            return code;
        }
    }

    /** 主体引用：只引用池与主体标识，不复制账号数据。 */
    public record SubjectRef(String poolId, String principalId) {
        public SubjectRef {
            if (poolId == null || poolId.isBlank() || principalId == null || principalId.isBlank()) {
                throw new RuleException(RuleCode.INVALID, "poolId and principalId required");
            }
        }
    }

    /** 任职类型：主职（PRIMARY）与兼职（PART_TIME）。 */
    public enum AssignmentKind { PRIMARY, PART_TIME }

    /** 任职区间：生效期间 [from, until)，until 为空表示长期有效。 */
    public record AssignmentInterval(String orgId, AssignmentKind kind, Instant from, Instant until) {
        public AssignmentInterval {
            if (orgId == null || orgId.isBlank() || kind == null || from == null) {
                throw new RuleException(RuleCode.INVALID, "orgId, kind and from required");
            }
            if (until != null && !until.isAfter(from)) {
                throw new RuleException(RuleCode.INVALID, "until must be after from");
            }
        }

        public boolean activeAt(Instant at) {
            return !at.isBefore(from) && (until == null || at.isBefore(until));
        }

        public Instant endOrMax() {
            return until == null ? Instant.MAX : until;
        }
    }

    /** 成员聚合：状态 ACTIVE/DISABLED，lifecycle_ver 随每次变更递增，任职列表不可变。 */
    public record Member(String memberId, String tenantId, SubjectRef subject, String status, long lifecycleVer,
                         List<AssignmentInterval> assignments) {
        public Member {
            assignments = List.copyOf(assignments);
        }

        public boolean active() {
            return "ACTIVE".equals(status);
        }

        public List<AssignmentInterval> assignmentsAt(Instant at) {
            List<AssignmentInterval> result = new ArrayList<>();
            for (AssignmentInterval interval : assignments) {
                if (interval.activeAt(at)) {
                    result.add(interval);
                }
            }
            return result;
        }
    }

    /** 确定性成员标识：租户 + 池 + 主体 → 稳定 member_id（跨租户独立，同主体在不同租户标识不同）。 */
    public static String memberId(String tenantId, SubjectRef subject) {
        if (tenantId == null || tenantId.isBlank() || subject == null) {
            throw new RuleException(RuleCode.INVALID, "tenantId and subject required");
        }
        return "mem_" + sha256Hex(tenantId + "|" + subject.poolId() + "|" + subject.principalId()).substring(0, 16);
    }

    /** 创建成员：初始 ACTIVE、lifecycle_ver=1、无任职。 */
    public static Member create(String tenantId, SubjectRef subject) {
        return new Member(memberId(tenantId, subject), tenantId, subject, "ACTIVE", 1L, List.of());
    }

    /** 授予任职：停用成员拒绝；主职与既有主职在时间上重叠拒绝；成功提升 lifecycle_ver。 */
    public static Member assign(Member current, AssignmentInterval interval) {
        Objects.requireNonNull(current, "member");
        Objects.requireNonNull(interval, "interval");
        if (!current.active()) {
            throw new RuleException(RuleCode.MEMBER_DISABLED, "member disabled");
        }
        if (interval.kind() == AssignmentKind.PRIMARY) {
            for (AssignmentInterval existing : current.assignments()) {
                if (existing.kind() == AssignmentKind.PRIMARY && overlaps(existing, interval)) {
                    throw new RuleException(RuleCode.PRIMARY_OVERLAP, "primary assignment overlaps");
                }
            }
        }
        List<AssignmentInterval> next = new ArrayList<>(current.assignments());
        next.add(interval);
        return new Member(current.memberId(), current.tenantId(), current.subject(), current.status(),
                current.lifecycleVer() + 1, next);
    }

    /**
     * 调岗：在 at 时刻关闭旧主职（until=at，若旧主职恰于 at 生效则移除），并从 at 起开启新主职。
     * 旧主职不存在或新主职与其余主职重叠均拒绝；原子变更提升一次 lifecycle_ver。
     */
    public static Member changePrimary(Member current, String newOrgId, Instant at) {
        Objects.requireNonNull(current, "member");
        if (newOrgId == null || newOrgId.isBlank() || at == null) {
            throw new RuleException(RuleCode.INVALID, "newOrgId and at required");
        }
        if (!current.active()) {
            throw new RuleException(RuleCode.MEMBER_DISABLED, "member disabled");
        }
        AssignmentInterval active = null;
        List<AssignmentInterval> activePrimaries = new ArrayList<>();
        for (AssignmentInterval existing : current.assignments()) {
            if (existing.kind() == AssignmentKind.PRIMARY && existing.activeAt(at)) {
                activePrimaries.add(existing);
            }
        }
        if (activePrimaries.isEmpty()) {
            throw new RuleException(RuleCode.NOT_FOUND, "no active primary at " + at);
        }
        if (activePrimaries.size() > 1) {
            throw new RuleException(RuleCode.PRIMARY_OVERLAP, "multiple active primaries at " + at);
        }
        active = activePrimaries.get(0);
        if (newOrgId.equals(active.orgId())) {
            throw new RuleException(RuleCode.INVALID, "same primary org");
        }
        List<AssignmentInterval> kept = new ArrayList<>();
        boolean replaced = false;
        for (AssignmentInterval existing : current.assignments()) {
            if (!replaced && existing.equals(active)) {
                replaced = true;
                if (existing.from().isBefore(at)) {
                    kept.add(new AssignmentInterval(existing.orgId(), AssignmentKind.PRIMARY, existing.from(), at));
                }
                continue;
            }
            kept.add(existing);
        }
        kept.add(new AssignmentInterval(newOrgId, AssignmentKind.PRIMARY, at, null));
        return new Member(current.memberId(), current.tenantId(), current.subject(), current.status(),
                current.lifecycleVer() + 1, kept);
    }

    /** 停用成员：关闭所有在 at 之后仍开放的任职（在 from 之前无有效区间则移除），状态 DISABLED 并提升 lifecycle_ver。 */
    public static Member dismiss(Member current, Instant at) {
        Objects.requireNonNull(current, "member");
        if (at == null) {
            throw new RuleException(RuleCode.INVALID, "at required");
        }
        if (!current.active()) {
            throw new RuleException(RuleCode.MEMBER_DISABLED, "member already disabled");
        }
        List<AssignmentInterval> closed = new ArrayList<>();
        for (AssignmentInterval existing : current.assignments()) {
            boolean changed = false;
            Instant until = existing.until();
            if (until == null || until.isAfter(at)) {
                until = at;
                changed = true;
            }
            if (until == null || !until.isAfter(existing.from())) {
                // 起始时间不早于停用时刻的区间直接移除
                continue;
            }
            closed.add(changed ? new AssignmentInterval(existing.orgId(), existing.kind(), existing.from(), until)
                    : existing);
        }
        return new Member(current.memberId(), current.tenantId(), current.subject(), "DISABLED",
                current.lifecycleVer() + 1, closed);
    }

    /** 两个半开区间 [from, until) 是否重叠。 */
    public static boolean overlaps(AssignmentInterval a, AssignmentInterval b) {
        return a.from().isBefore(b.endOrMax()) && b.from().isBefore(a.endOrMax());
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException("sha256 unavailable", error);
        }
    }
}
