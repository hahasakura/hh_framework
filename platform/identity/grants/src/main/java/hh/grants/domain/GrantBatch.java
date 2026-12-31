package hh.grants.domain;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import java.util.function.Function;

/**
 * P05 授权领域入口（BC-004）：按租户/产品/角色/生效组织/期限授予成员或组。
 * 提供批量预览（绑定操作者、上下文、角色版本、原因与变更摘要）、APPLY 单批 CAS、全量校验后原子增撤、
 * 授权上限与互斥职责检查、授权决策（含开始不含结束）与唯一审计行；任何一项受阻整批零写。
 * 协作端口以内存实现 {@link GrantRepository#saveIfVersion} 与 {@link EpochPort#current} 注入时钟/代次。
 */
public final class GrantBatch {
    private GrantBatch() {
    }

    public static final class GrantException extends RuntimeException {
        private final String reason;

        public GrantException(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public enum PrincipalKind { MEMBER, GROUP }

    public record GrantChange(PrincipalKind kind, String principalId, String orgId, String policyId,
                              String operation, Set<String> permissions, Instant startsAt, Instant endsAt) {
        boolean isAdd() {
            return "ADD".equals(operation);
        }

        String targetKey() {
            return kind + ":" + principalId + ":" + orgId + ":" + policyId;
        }
    }

    public record Grant(long id, String tenantId, String appId, String roleId, PrincipalKind kind, String principalId,
                        String orgId, String policyId, Set<String> permissions, Instant startsAt, Instant endsAt) {
    }

    public record PreviewResult(String previewRef, String roleId, int version, List<String> added, List<String> removed,
                                List<String> blocked, List<String> unchanged, List<Grant> migrated, String reason) {
    }

    public record GrantsChanged(List<Long> added, List<Long> removed, int version, List<String> unchanged) {
    }

    public record Decision(boolean allow, String reason) {
    }

    public record Audit(long seq, String batchId, String actor, String tenantId, String roleId, String action,
                        int versionBefore, int versionAfter, String digest) {
    }

    public record Preview(String previewRef, String actor, String context, String tenantId, String roleId, int version,
                          String reason, String digest, Instant expiresAt, boolean consumed) {
    }

    public static final class Role {
        String tenantId;
        String appId;
        String roleId;
        Set<String> ceiling;
        Set<String> conflicts;
        boolean enabled;
        int version;

        Role(String tenantId, String appId, String roleId, Set<String> ceiling, Set<String> conflicts, boolean enabled, int version) {
            this.tenantId = tenantId;
            this.appId = appId;
            this.roleId = roleId;
            this.ceiling = new LinkedHashSet<>(ceiling);
            this.conflicts = new LinkedHashSet<>(conflicts);
            this.enabled = enabled;
            this.version = version;
        }
    }

    /** 协作端口：按版本 CAS 原子保存；当前实现提供同进程原子语义（synchronized）。 */
    public interface GrantRepository {
        void saveIfVersion(String tenantId, String roleId, int expectedVersion, Function<Role, Role> mutate);
    }

    /** 协作端口：当前授权代次/纪元，用于预览后身份变化检测。 */
    public interface EpochPort {
        long current(String actor, String context);
    }

    /** 内存账本：角色、授权行、审计（批次唯一）、预览与幂等提交结果。 */
    public static final class Ledger implements GrantRepository, EpochPort {
        private final Map<String, Role> roles = new LinkedHashMap<>();
        private final Map<String, Grant> grants = new LinkedHashMap<>();
        private final Map<String, Preview> previews = new LinkedHashMap<>();
        private final Map<String, Long> previewEpochs = new LinkedHashMap<>();
        private final Map<String, GrantsChanged> idemResults = new LinkedHashMap<>();
        private final Map<String, String> idemDigest = new LinkedHashMap<>();
        private final List<Audit> audits = new ArrayList<>();
        private final Map<String, Set<String>> groups = new LinkedHashMap<>();
        private final Map<String, Integer> groupVersions = new LinkedHashMap<>();
        private final Map<String, Set<String>> activeRolesByPrincipal = new LinkedHashMap<>();
        private long grantSeq = 0;
        private final Map<String, Long> actorEpoch = new LinkedHashMap<>();
        private final Map<String, Instant> clock = new LinkedHashMap<>();

        public synchronized Role createRole(String tenantId, String appId, String roleId, Set<String> ceiling,
                                            Set<String> conflicts, boolean enabled, int version, Set<String> legacyBindingKeys) {
            if (roles.containsKey(roleId)) {
                throw new GrantException("ROLE_EXISTS");
            }
            Role role = new Role(tenantId, appId, roleId, ceiling, conflicts, enabled, version);
            roles.put(roleId, role);
            // 迁移兼容：既有绑定转为规范授权行，保持原键不重复
            if (legacyBindingKeys != null) {
                for (String key : legacyBindingKeys) {
                    String[] p = key.split("\\|");
                    Grant g = new Grant(++grantSeq, tenantId, appId, roleId, PrincipalKind.valueOf(p[0]), p[1], p[2], p[3],
                            Set.of("legacy"), p.length > 4 ? Instant.parse(p[4]) : Instant.EPOCH,
                            p.length > 5 ? Instant.parse(p[5]) : Instant.parse("9999-12-31T00:00:00Z"));
                    grants.put(g.id + ":" + key, g);
                }
            }
            return role;
        }

        public synchronized void touchActor(String actor, String context) {
            actorEpoch.merge(actor + "|" + context, 1L, Long::sum);
        }

        @Override
        public long current(String actor, String context) {
            return actorEpoch.getOrDefault(actor + "|" + context, 0L);
        }

        @Override
        public synchronized void saveIfVersion(String tenantId, String roleId, int expectedVersion, Function<Role, Role> mutate) {
            Role role = requireRole(tenantId, roleId);
            if (role.version != expectedVersion) {
                throw new GrantException("STALE_VERSION");
            }
            Role updated = mutate.apply(role);
            updated.version = expectedVersion + 1;
            roles.put(roleId, updated);
        }

        private Role requireRole(String tenantId, String roleId) {
            Role role = roles.get(roleId);
            if (role == null) {
                throw new GrantException("ROLE_NOT_FOUND");
            }
            if (!Objects.equals(role.tenantId, tenantId)) {
                throw new GrantException("TENANT_MISMATCH");
            }
            return role;
        }

        public synchronized PreviewResult preview(String actor, String context, String tenantId, String roleId,
                                                  int expectedVersion, String reason, List<GrantChange> changes,
                                                  Set<String> actorCeiling, Instant now, Duration ttl) {
            requireActor(actor, context, reason);
            Role role = requireRole(tenantId, roleId);
            if (role.version != expectedVersion) {
                throw new GrantException("STALE_VERSION");
            }
            List<GrantChange> normalized = validateChanges(role, actorCeiling, changes, now);
            List<String> added = new ArrayList<>();
            List<String> removed = new ArrayList<>();
            List<String> blocked = new ArrayList<>();
            List<String> unchanged = new ArrayList<>();
            for (GrantChange change : normalized) {
                String target = change.targetKey();
                Grant existing = findActiveGrant(role, change);
                if (change.isAdd()) {
                    if (existing != null) {
                        unchanged.add(target);
                    } else if (hasConflictingRole(role, change, now)) {
                        blocked.add(change.principalId());
                    } else {
                        added.add(target);
                    }
                } else {
                    if (existing == null) {
                        unchanged.add(target);
                    } else {
                        removed.add(target);
                    }
                }
            }
            String digest = digest(roleId, expectedVersion, reason, normalized);
            String ref = "pv-" + digest.substring(0, 16) + "-" + (previews.size() + 1);
            Preview preview = new Preview(ref, actor, context, tenantId, roleId, expectedVersion, reason, digest,
                    now.plus(ttl), false);
            previews.put(ref, preview);
            previewEpochs.put(ref, current(actor, context));
            return new PreviewResult(ref, roleId, expectedVersion, added, removed, blocked, unchanged, List.of(), reason);
        }

        public synchronized GrantsChanged apply(String actor, String context, String tenantId, String roleId,
                                                int expectedVersion, String reason, List<GrantChange> changes,
                                                String previewRef, String idemKey, Set<String> actorCeiling, Instant now) {
            if (previewRef == null || previewRef.isBlank() || idemKey == null || idemKey.isBlank()) {
                throw new GrantException("INVALID_INPUT");
            }
            String key = idemKey;
            if (idemResults.containsKey(key)) {
                String digest = digest(roleId, expectedVersion, reason, validateForDigest(roleId, expectedVersion, reason, changes));
                if (!digest.equals(idemDigest.get(key))) {
                    throw new GrantException("IDEM_KEY_CONFLICT");
                }
                return idemResults.get(key);
            }
            Preview preview = previews.get(previewRef);
            if (preview == null) {
                throw new GrantException("PREVIEW_REQUIRED");
            }
            if (preview.consumed()) {
                throw new GrantException("PREVIEW_CONSUMED");
            }
            if (!preview.actor().equals(actor) || !preview.context().equals(context)) {
                throw new GrantException("FORBIDDEN");
            }
            if (!preview.tenantId().equals(tenantId) || !preview.roleId().equals(roleId)
                    || preview.version() != expectedVersion || !preview.reason().equals(reason)) {
                throw new GrantException("PREVIEW_MISMATCH");
            }
            List<GrantChange> normalized = validateChanges(requireRole(tenantId, roleId), actorCeiling, changes, now);
            String digest = digest(roleId, expectedVersion, reason, normalized);
            if (!digest.equals(preview.digest())) {
                throw new GrantException("PREVIEW_MISMATCH");
            }
            if (!now.isBefore(preview.expiresAt())) {
                throw new GrantException("PREVIEW_EXPIRED");
            }
            if (current(actor, context) != previewEpochs.get(previewRef)) {
                throw new GrantException("REAUTHORIZE_REQUIRED");
            }
            Role role = requireRole(tenantId, roleId);
            if (role.version != expectedVersion) {
                throw new GrantException("STALE_VERSION");
            }
            List<String> blocked = new ArrayList<>();
            for (GrantChange change : normalized) {
                if (change.isAdd() && findActiveGrant(role, change) == null && hasConflictingRole(role, change, now)) {
                    blocked.add(change.principalId());
                }
            }
            if (!blocked.isEmpty()) {
                // 一名目标冲突全批零写，剔除受阻对象后重新预览
                throw new GrantException("BLOCKED_CONFLICT");
            }
            List<Long> added = new ArrayList<>();
            List<Long> removed = new ArrayList<>();
            List<String> unchanged = new ArrayList<>();
            final int[] versionAfter = {expectedVersion};
            saveIfVersion(tenantId, roleId, expectedVersion, currentRole -> {
                for (GrantChange change : normalized) {
                    Grant existing = findActiveGrant(currentRole, change);
                    if (change.isAdd()) {
                        if (existing != null) {
                            unchanged.add(change.targetKey());
                        } else {
                            Grant g = new Grant(++grantSeq, tenantId, currentRole.appId, roleId, change.kind(),
                                    change.principalId(), change.orgId(), change.policyId(), Set.copyOf(change.permissions()),
                                    change.startsAt(), change.endsAt());
                            grants.put(grantKey(g), g);
                            added.add(g.id());
                            activeRolesByPrincipal.computeIfAbsent(change.principalId(), k -> new LinkedHashSet<>()).add(roleId);
                        }
                    } else if (existing != null) {
                        grants.remove(grantKey(existing));
                        removed.add(existing.id());
                        Set<String> set = activeRolesByPrincipal.get(existing.principalId());
                        if (set != null) {
                            set.remove(roleId);
                        }
                    } else {
                        unchanged.add(change.targetKey());
                    }
                }
                return currentRole;
            });
            versionAfter[0] = expectedVersion + 1;
            audits.add(new Audit(audits.size() + 1L, idemKey, actor, tenantId, roleId, "GRANT_BATCH",
                    expectedVersion, expectedVersion + 1, digest));
            previews.put(previewRef, new Preview(preview.previewRef(), preview.actor(), preview.context(), preview.tenantId(),
                    preview.roleId(), preview.version(), preview.reason(), preview.digest(), preview.expiresAt(), true));
            GrantsChanged changed = new GrantsChanged(List.copyOf(added), List.copyOf(removed), versionAfter[0], List.copyOf(unchanged));
            idemResults.put(key, changed);
            idemDigest.put(key, digest);
            return changed;
        }

        public synchronized void setRoleEnabled(String tenantId, String roleId, boolean enabled) {
            requireRole(tenantId, roleId).enabled = enabled;
        }

        public synchronized int saveGroup(String tenantId, String groupId, List<String> members, int expectedVersion) {
            int current = groupVersions.getOrDefault(groupId, 0);
            if (current != expectedVersion) {
                throw new GrantException("STALE_VERSION");
            }
            groups.put(groupId, new LinkedHashSet<>(members));
            groupVersions.put(groupId, expectedVersion + 1);
            return expectedVersion + 1;
        }

        public synchronized Decision authorize(String memberId, String roleId, String permission, Instant now,
                                               int generation, int expectedGeneration) {
            if (generation != expectedGeneration) {
                throw new GrantException("GENERATION_MISMATCH");
            }
            if (memberId == null || roleId == null || permission == null) {
                throw new GrantException("INVALID_INPUT");
            }
            boolean hasGrant = false;
            for (Grant grant : grants.values()) {
                if (!grant.roleId().equals(roleId) || !grant.principalId().equals(memberId)) {
                    continue;
                }
                // 服务时钟含起不含止
                if (now.isBefore(grant.startsAt()) || !now.isBefore(grant.endsAt())) {
                    continue;
                }
                hasGrant = true;
                if (!grant.permissions().contains(permission)) {
                    return new Decision(false, "PERMISSION_DENIED");
                }
                Role role = roles.get(roleId);
                if (role != null && !role.enabled) {
                    return new Decision(false, "ROLE_CLOSED");
                }
                return new Decision(true, "ALLOW");
            }
            return new Decision(false, hasGrant ? "PERMISSION_DENIED" : "NO_GRANT");
        }

        public synchronized List<Grant> listGrants(String tenantId) {
            return grants.values().stream().filter(g -> g.tenantId().equals(tenantId))
                    .sorted(Comparator.comparingLong(Grant::id)).toList();
        }

        public synchronized List<Audit> audits() {
            return List.copyOf(audits);
        }

        public synchronized List<Audit> auditsFor(String roleId) {
            return audits.stream().filter(a -> a.roleId().equals(roleId)).toList();
        }

        public synchronized int roleVersion(String roleId) {
            return roles.get(roleId).version;
        }

        public synchronized Set<String> groupMembers(String groupId) {
            return Set.copyOf(groups.getOrDefault(groupId, Set.of()));
        }

        private Grant findActiveGrant(Role role, GrantChange change) {
            for (Grant g : grants.values()) {
                if (g.tenantId().equals(role.tenantId) && g.roleId().equals(role.roleId)
                        && g.kind() == change.kind() && g.principalId().equals(change.principalId())
                        && g.orgId().equals(change.orgId()) && g.policyId().equals(change.policyId())) {
                    return g;
                }
            }
            return null;
        }

        private boolean hasConflictingRole(Role role, GrantChange change, Instant now) {
            Set<String> principalRoles = activeRolesByPrincipal.getOrDefault(change.principalId(), Set.of());
            for (String conflict : role.conflicts) {
                if (principalRoles.contains(conflict)) {
                    // 同主体任一有效冲突角色即视为受阻，需独立剔除或撤销
                    for (Grant g : grants.values()) {
                        if (g.principalId().equals(change.principalId()) && g.roleId().equals(conflict)
                                && now.isBefore(g.endsAt()) && !now.isBefore(g.startsAt())) {
                            return true;
                        }
                    }
                }
            }
            return false;
        }

        private List<GrantChange> validateChanges(Role role, Set<String> actorCeiling, List<GrantChange> changes, Instant now) {
            if (changes == null || changes.isEmpty()) {
                throw new GrantException("INVALID_INPUT");
            }
            Set<String> seen = new LinkedHashSet<>();
            Set<String> positive = new LinkedHashSet<>();
            Set<String> negative = new LinkedHashSet<>();
            for (GrantChange change : changes) {
                if (change == null || change.kind() == null || blank(change.principalId()) || blank(change.orgId())
                        || blank(change.policyId()) || !("ADD".equals(change.operation) || "REMOVE".equals(change.operation))
                        || change.startsAt() == null || change.endsAt() == null || !change.startsAt().isBefore(change.endsAt())) {
                    throw new GrantException("INVALID_INPUT");
                }
                String key = change.targetKey();
                if (!seen.add(key + "|" + change.operation())) {
                    // 重复目标整批拒绝，零写
                    throw new GrantException("DUPLICATE_CHANGE");
                }
                (change.isAdd() ? positive : negative).add(key);
            }
            for (String key : positive) {
                if (negative.contains(key)) {
                    throw new GrantException("OPPOSITE_CHANGE");
                }
            }
            for (GrantChange change : changes) {
                if (!change.isAdd()) {
                    continue;
                }
                if (!role.enabled) {
                    throw new GrantException("ROLE_CLOSED");
                }
                if (!role.ceiling.containsAll(change.permissions())) {
                    throw new GrantException("FORBIDDEN");
                }
                if (actorCeiling == null || !actorCeiling.containsAll(change.permissions())) {
                    // 超出操作者授权上限整批拒绝
                    throw new GrantException("FORBIDDEN");
                }
            }
            List<GrantChange> copy = new ArrayList<>(changes);
            copy.sort(Comparator.comparing(GrantChange::targetKey));
            return copy;
        }

        private List<GrantChange> validateForDigest(String roleId, int version, String reason, List<GrantChange> changes) {
            if (changes == null) {
                throw new GrantException("INVALID_INPUT");
            }
            List<GrantChange> copy = new ArrayList<>(changes);
            copy.sort(Comparator.comparing(GrantChange::targetKey));
            return copy;
        }

        private static void requireActor(String actor, String context, String reason) {
            if (blank(actor) || blank(context) || blank(reason)) {
                throw new GrantException("INVALID_INPUT");
            }
        }

        private static String grantKey(Grant g) {
            return g.tenantId() + "|" + g.roleId() + "|" + g.kind() + "|" + g.principalId() + "|" + g.orgId() + "|" + g.policyId();
        }

        private static String digest(String roleId, int version, String reason, List<GrantChange> changes) {
            StringBuilder sb = new StringBuilder(roleId).append('|').append(version).append('|').append(reason);
            for (GrantChange c : changes) {
                sb.append('|').append(c.targetKey()).append(',').append(c.operation()).append(',')
                        .append(new TreeSet<>(c.permissions())).append(',').append(c.startsAt()).append(',').append(c.endsAt());
            }
            try {
                byte[] hash = MessageDigest.getInstance("SHA-256").digest(sb.toString().getBytes(StandardCharsets.UTF_8));
                return Base64.getUrlEncoder().withoutPadding().encodeToString(hash);
            } catch (Exception error) {
                throw new IllegalStateException(error);
            }
        }

        private static boolean blank(String v) {
            return v == null || v.isBlank();
        }
    }
}
