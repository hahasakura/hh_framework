package hh.definition.domain;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * BC-009 版本化审批定义聚合（M04）。
 *
 * <p>支持草稿、发布、停用、顺序节点（指定成员或岗位）与按编号/修订查询。
 * 草稿可修改；发布后冻结不可原地改写；停用只拒绝新发起，已有发布版本和存量引用保持可查。
 * 新申请仅使用当前有效发布版本；空节点、循环节点、无有效审批人和跨租户岗位均拒绝。</p>
 */
public final class Definition {
    /** 定义命令：保存草稿、发布或停用。 */
    public enum Action { DRAFT, PUBLISH, DISABLE }

    /** 定义状态：草稿、已发布、已停用。 */
    public enum Status { DRAFT, PUBLISHED, DISABLED }

    /** 调用者身份：admin/manager 管理流程定义，member 仅按租户读取。 */
    public record Actor(String tenantId, String role) {
        public static Actor admin(String tenantId) {
            return new Actor(tenantId, "admin");
        }

        public static Actor manager(String tenantId) {
            return new Actor(tenantId, "manager");
        }

        public static Actor member(String tenantId) {
            return new Actor(tenantId, "member");
        }
    }

    /** 审批人资格解析结果：租户不匹配视为跨租户岗位/成员，active=false 为无有效审批人。 */
    public record Approver(String tenantId, boolean active) {}

    /** 审批人资格协作端口；由身份与目录模块实现，领域层不直接读取其他域数据。 */
    public interface ActorEligibility {
        Approver resolve(String tenantId, String type, String assigneeId);
    }

    /** 顺序审批节点：ordinal 从 1 连续递增，type 为 MEMBER 或 POSITION。 */
    public record Step(int ordinal, String type, String assigneeId) {}

    /** 定义版本视图；发布后的记录不可修改。 */
    public record DefinitionView(String id, String code, int revision, List<Step> steps,
                                 String status, long version) {
        public DefinitionView {
            steps = List.copyOf(steps);
        }
    }

    /** 定义目录列表与当前受影响的有效定义数量。 */
    public record Catalog(List<DefinitionView> items, int affected) {
        public Catalog {
            items = List.copyOf(items);
        }
    }

    /** 定义领域拒绝异常；reason 为稳定机器可读原因码。 */
    public static final class DefinitionException extends RuntimeException {
        private final String reason;

        public DefinitionException(String reason, String message) {
            super(message);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    private final String tenantId;
    private final Map<String, DefinitionView> byId = new LinkedHashMap<>();
    private final Map<String, List<DefinitionView>> versionsByCode = new LinkedHashMap<>();
    private final Map<String, String> activeIdByCode = new LinkedHashMap<>();

    private Definition(String tenantId) {
        this.tenantId = tenantId;
    }

    /** 打开绑定租户的审批定义聚合。 */
    public static Definition open(String tenantId) {
        if (tenantId == null || tenantId.isBlank()) throw new DefinitionException("INVALID_INPUT", "租户不能为空");
        return new Definition(tenantId.trim());
    }

    public String tenantId() {
        return tenantId;
    }

    /**
     * 执行定义命令：DRAFT 创建或修改草稿，PUBLISH 校验并冻结发布版本，DISABLE 停用当前发布版本。
     * expectedVersion 为乐观并发版本，旧版本覆盖一律拒绝。
     */
    public synchronized DefinitionView change(Actor actor, String id, String code, List<Step> steps,
                                              Action action, long expectedVersion, ActorEligibility eligibility) {
        requireTenant(actor);
        requireManager(actor);
        if (action == null) throw new DefinitionException("INVALID_ACTION", "命令动作不能为空");
        if (isBlank(id)) throw new DefinitionException("INVALID_INPUT", "定义编号不能为空");
        String definitionId = id.trim();
        DefinitionView existing = byId.get(definitionId);

        if (action == Action.DRAFT) {
            List<Step> normalized = normalizeSteps(steps);
            if (existing == null) {
                if (expectedVersion != 0) throw new DefinitionException("VERSION_CONFLICT", "定义版本冲突");
                if (isBlank(code)) throw new DefinitionException("INVALID_INPUT", "定义编码不能为空");
                String normalizedCode = code.trim();
                int nextRevision = versionsByCode.getOrDefault(normalizedCode, List.of()).stream()
                        .mapToInt(DefinitionView::revision).max().orElse(0) + 1;
                DefinitionView draft = new DefinitionView(definitionId, normalizedCode, nextRevision,
                        normalized, Status.DRAFT.name(), 1);
                byId.put(definitionId, draft);
                versionsByCode.computeIfAbsent(normalizedCode, key -> new ArrayList<>()).add(draft);
                return draft;
            }
            requireVersion(existing, expectedVersion);
            if (!Status.DRAFT.name().equals(existing.status())) {
                throw new DefinitionException("IMMUTABLE_PUBLISHED", "已发布或停用定义不可原地改写");
            }
            if (!isBlank(code) && !existing.code().equals(code.trim())) {
                throw new DefinitionException("IMMUTABLE_CODE", "定义编码不可变更");
            }
            DefinitionView updated = new DefinitionView(definitionId, existing.code(), existing.revision(),
                    normalized, Status.DRAFT.name(), existing.version() + 1);
            replaceVersion(existing, updated);
            return updated;
        }

        if (existing == null) throw new DefinitionException("DEFINITION_NOT_FOUND", "审批定义不存在");
        requireVersion(existing, expectedVersion);

        if (action == Action.PUBLISH) {
            if (!Status.DRAFT.name().equals(existing.status())) {
                throw new DefinitionException("INVALID_STATE", "仅草稿可发布");
            }
            if (eligibility == null) throw new DefinitionException("NO_ELIGIBLE_APPROVER", "缺少审批人资格校验");
            validateEligibility(existing.steps(), eligibility);
            DefinitionView published = new DefinitionView(existing.id(), existing.code(), existing.revision(),
                    existing.steps(), Status.PUBLISHED.name(), existing.version() + 1);
            replaceVersion(existing, published);
            activeIdByCode.put(published.code(), published.id());
            return published;
        }

        // DISABLE：仅停用已发布版本，保留原版本内容和编号供存量实例引用
        if (!Status.PUBLISHED.name().equals(existing.status())) {
            throw new DefinitionException("INVALID_STATE", "仅已发布定义可停用");
        }
        DefinitionView disabled = new DefinitionView(existing.id(), existing.code(), existing.revision(),
                existing.steps(), Status.DISABLED.name(), existing.version() + 1);
        replaceVersion(existing, disabled);
        if (definitionId.equals(activeIdByCode.get(existing.code()))) {
            activeIdByCode.remove(existing.code());
        }
        return disabled;
    }

    /** 按定义编号取得任意历史版本（含已发布旧版本）。 */
    public Optional<DefinitionView> findById(Actor actor, String id) {
        requireTenant(actor);
        return Optional.ofNullable(byId.get(id));
    }

    /** 按编码与修订号取得历史版本。 */
    public Optional<DefinitionView> byRevision(Actor actor, String code, int revision) {
        requireTenant(actor);
        for (DefinitionView version : versionsByCode.getOrDefault(code, List.of())) {
            if (version.revision() == revision) return Optional.of(version);
        }
        return Optional.empty();
    }

    /** 当前有效发布版本：新申请只能使用该版本；停用后为空。 */
    public Optional<DefinitionView> effective(Actor actor, String code) {
        requireTenant(actor);
        String activeId = activeIdByCode.get(code);
        return activeId == null ? Optional.empty() : Optional.ofNullable(byId.get(activeId));
    }

    /** 定义目录列表：每个编码返回最新版本，并统计当前有效定义数作为修改影响提示。 */
    public Catalog list(Actor actor) {
        requireTenant(actor);
        List<DefinitionView> items = new ArrayList<>();
        for (List<DefinitionView> versions : versionsByCode.values()) {
            if (!versions.isEmpty()) items.add(versions.get(versions.size() - 1));
        }
        return new Catalog(items, activeIdByCode.size());
    }

    private void validateEligibility(List<Step> steps, ActorEligibility eligibility) {
        for (Step step : steps) {
            Approver approver = eligibility.resolve(tenantId, step.type(), step.assigneeId());
            if (approver == null) throw new DefinitionException("NO_ELIGIBLE_APPROVER", "节点无有效审批人");
            if (approver.tenantId() == null || !tenantId.equals(approver.tenantId())) {
                throw new DefinitionException("CROSS_TENANT_ACTOR", "跨租户岗位或成员不可作为审批人");
            }
            if (!approver.active()) throw new DefinitionException("NO_ELIGIBLE_APPROVER", "节点无有效审批人");
        }
    }

    /** 校验顺序节点：至少一个节点、序号连续、类型合法、无重复序号造成的循环。 */
    private static List<Step> normalizeSteps(List<Step> steps) {
        if (steps == null || steps.isEmpty()) throw new DefinitionException("EMPTY_STEPS", "审批节点不能为空");
        Set<Integer> ordinals = new LinkedHashSet<>();
        for (Step step : steps) {
            if (step == null) throw new DefinitionException("INVALID_STEPS", "节点不能为空");
            if (step.ordinal() <= 0) throw new DefinitionException("INVALID_STEPS", "节点序号必须为正整数");
            if (!ordinals.add(step.ordinal())) throw new DefinitionException("CYCLE", "节点序号重复或成环");
            if (!"MEMBER".equals(step.type()) && !"POSITION".equals(step.type())) {
                throw new DefinitionException("INVALID_ACTOR_RULE", "节点审批人类型仅支持 MEMBER 或 POSITION");
            }
            if (isBlank(step.assigneeId())) throw new DefinitionException("INVALID_ACTOR_RULE", "节点审批人不能为空");
        }
        List<Step> sorted = new ArrayList<>(steps);
        sorted.sort(Comparator.comparingInt(Step::ordinal));
        for (int index = 0; index < sorted.size(); index++) {
            if (sorted.get(index).ordinal() != index + 1) {
                throw new DefinitionException("INVALID_STEPS", "节点序号必须从 1 连续递增");
            }
        }
        return List.copyOf(sorted);
    }

    private void replaceVersion(DefinitionView previous, DefinitionView next) {
        byId.put(next.id(), next);
        List<DefinitionView> versions = versionsByCode.get(previous.code());
        for (int index = 0; index < versions.size(); index++) {
            if (versions.get(index).id().equals(previous.id())) {
                versions.set(index, next);
                return;
            }
        }
        versions.add(next);
    }

    private void requireVersion(DefinitionView existing, long expectedVersion) {
        if (existing.version() != expectedVersion) throw new DefinitionException("VERSION_CONFLICT", "定义版本冲突");
    }

    private void requireTenant(Actor actor) {
        if (actor == null || isBlank(actor.tenantId())) throw new DefinitionException("FORBIDDEN", "缺少租户身份");
        if (!tenantId.equals(actor.tenantId())) throw new DefinitionException("CROSS_TENANT", "不能跨租户读取或编辑审批定义");
    }

    private void requireManager(Actor actor) {
        if (!"admin".equals(actor.role()) && !"manager".equals(actor.role())) {
            throw new DefinitionException("FORBIDDEN", "无流程管理权限");
        }
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }
}
