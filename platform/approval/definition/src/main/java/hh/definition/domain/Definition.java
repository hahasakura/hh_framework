package hh.definition.domain;

import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * M04 版本化审批定义：发布后版本不可原地改写，旧版本可按编号取得，新申请只使用有效版本；
 * 发布前校验空节点、重复节点、循环、无有效审批人、跨租户岗位与未知后继节点，拒绝时零写入。
 */
public final class Definition {
    public static final class DefinitionException extends RuntimeException {
        private final String reason;
        public DefinitionException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Node(String id, String name, List<String> approverUserIds, String tenantId, List<String> nextNodeIds) {
    }

    public record Version(String definitionId, String tenantId, int version, List<Node> nodes, boolean published,
                          Instant effectiveFrom, Instant effectiveTo) {
    }

    public record StartResult(String definitionId, int version, List<String> nodeIds) {
    }

    private final Map<String, List<Version>> versions = new LinkedHashMap<>();
    private final Set<String> sealedVersions = new LinkedHashSet<>();

    /**
     * 发布新版本：先全量校验审批图，任何违规整批拒绝不落库；成功版本号递增并标记已发布不可改写。
     */
    public synchronized Version publish(String definitionId, String tenantId, List<Node> nodes,
                                        Instant effectiveFrom, Instant effectiveTo) {
        if (blank(definitionId) || blank(tenantId) || nodes == null || effectiveFrom == null || effectiveTo == null
                || !effectiveFrom.isBefore(effectiveTo)) {
            throw new DefinitionException("INVALID_INPUT");
        }
        validateGraph(tenantId, nodes);
        List<Version> list = versions.computeIfAbsent(definitionId, k -> new ArrayList<>());
        for (Version existing : list) {
            if (existing.tenantId().equals(tenantId) && existing.effectiveFrom().isBefore(effectiveTo)
                    && effectiveFrom.isBefore(existing.effectiveTo())) {
                // 同租户生效区间重叠的发布版本冲突
                throw new DefinitionException("EFFECTIVE_WINDOW_OVERLAP");
            }
        }
        int number = list.size() + 1;
        Version v = new Version(definitionId, tenantId, number, List.copyOf(copyNodes(nodes)), true, effectiveFrom, effectiveTo);
        list.add(v);
        sealedVersions.add(key(definitionId, number));
        return v;
    }

    /** 已发布定义不可原地改写 */
    public synchronized Version updatePublished(String definitionId, int version, List<Node> newNodes, Instant now) {
        if (sealedVersions.contains(key(definitionId, version))) {
            throw new DefinitionException("PUBLISHED_IMMUTABLE");
        }
        throw new DefinitionException("VERSION_NOT_FOUND");
    }

    /** 旧版本可按编号取得 */
    public synchronized Version get(String definitionId, int version) {
        List<Version> list = versions.get(definitionId);
        if (list != null) {
            for (Version v : list) {
                if (v.version() == version) return v;
            }
        }
        throw new DefinitionException("VERSION_NOT_FOUND");
    }

    /** 新申请使用当前时间有效版本（含起不含止）；无有效版本拒绝 */
    public synchronized StartResult startInstance(String definitionId, String tenantId, Instant now) {
        if (blank(definitionId) || blank(tenantId) || now == null) throw new DefinitionException("INVALID_INPUT");
        List<Version> list = versions.get(definitionId);
        Version effective = null;
        if (list != null) {
            for (Version v : list) {
                if (v.tenantId().equals(tenantId) && v.published() && !now.isBefore(v.effectiveFrom()) && now.isBefore(v.effectiveTo())) {
                    if (effective == null || v.version() > effective.version()) effective = v;
                }
            }
        }
        if (effective == null) throw new DefinitionException("NO_EFFECTIVE_VERSION");
        List<String> nodeIds = effective.nodes().stream().map(Node::id).toList();
        return new StartResult(definitionId, effective.version(), nodeIds);
    }

    public synchronized int versionCount(String definitionId) {
        return versions.getOrDefault(definitionId, List.of()).size();
    }

    private static void validateGraph(String tenantId, List<Node> nodes) {
        if (nodes.isEmpty()) throw new DefinitionException("EMPTY_NODES");
        Map<String, Node> byId = new LinkedHashMap<>();
        for (Node node : nodes) {
            if (node == null || blank(node.id()) || blank(node.name())) throw new DefinitionException("INVALID_NODE");
            if (byId.containsKey(node.id())) throw new DefinitionException("DUPLICATE_NODE");
            if (!tenantId.equals(node.tenantId())) throw new DefinitionException("CROSS_TENANT_POST");
            if (node.approverUserIds() == null || node.approverUserIds().isEmpty()
                    || node.approverUserIds().stream().anyMatch(Definition::blank)) {
                throw new DefinitionException("NO_VALID_APPROVER");
            }
            byId.put(node.id(), node);
        }
        for (Node node : nodes) {
            if (node.nextNodeIds() != null) {
                for (String next : node.nextNodeIds()) {
                    if (!byId.containsKey(next)) throw new DefinitionException("UNKNOWN_NEXT_NODE");
                }
            }
        }
        // DFS 检测环
        Map<String, Integer> color = new LinkedHashMap<>();
        for (String id : byId.keySet()) {
            if (color.getOrDefault(id, 0) == 0) {
                if (hasCycle(id, byId, color)) throw new DefinitionException("CYCLE_DETECTED");
            }
        }
    }

    private static boolean hasCycle(String id, Map<String, Node> byId, Map<String, Integer> color) {
        color.put(id, 1);
        Node node = byId.get(id);
        if (node.nextNodeIds() != null) {
            for (String next : node.nextNodeIds()) {
                int state = color.getOrDefault(next, 0);
                if (state == 1) return true;
                if (state == 0 && hasCycle(next, byId, color)) return true;
            }
        }
        color.put(id, 2);
        return false;
    }

    private static List<Node> copyNodes(List<Node> nodes) {
        List<Node> copy = new ArrayList<>();
        for (Node n : nodes) {
            copy.add(new Node(n.id(), n.name(), List.copyOf(n.approverUserIds()), n.tenantId(),
                    n.nextNodeIds() == null ? List.of() : List.copyOf(n.nextNodeIds())));
        }
        return copy;
    }

    private static String key(String definitionId, int version) {
        return definitionId + "#" + version;
    }

    private static boolean blank(String v) {
        return v == null || v.isBlank();
    }
}
