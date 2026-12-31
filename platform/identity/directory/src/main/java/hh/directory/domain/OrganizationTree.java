package hh.directory.domain;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * P03 BC-003 部门树聚合（纯领域）：维护无环不变量、移动时 CAS 版本校验与跨租户拒绝。
 *
 * <p>move(node, parent, version) 返回新的不可变节点；应用层在同一事务内锁定租户/树与全部节点后调用，
 * 并发互换父级时后执行的一方会被环检测拒绝，不会形成环。
 */
public final class OrganizationTree {
    private OrganizationTree() {
    }

    /** 组织节点：tenantId 归属 + 父节点 + 乐观版本。 */
    public record Node(String orgId, String tenantId, String parentId, String name, long version) {
        public Node {
            if (orgId == null || orgId.isBlank() || tenantId == null || tenantId.isBlank()) {
                throw new Membership.RuleException(Membership.RuleCode.INVALID, "orgId and tenantId required");
            }
        }
    }

    /**
     * 移动节点到新父节点：节点必须属于本租户；新父必须同租户；新父为自身或其后代（含已有数据环）拒绝；
     * 节点版本与 expectedVersion 不符拒绝。返回移动后的新节点（版本 +1）。
     */
    public static Node move(Map<String, Node> nodes, String tenantId, String orgId, String newParentId,
                            long expectedVersion) {
        Node node = requireInTenant(nodes, tenantId, orgId);
        if (node.version() != expectedVersion) {
            throw new Membership.RuleException(Membership.RuleCode.VERSION_CONFLICT, "org version conflict");
        }
        if (newParentId == null || newParentId.isBlank()) {
            throw new Membership.RuleException(Membership.RuleCode.INVALID, "parent required");
        }
        if (newParentId.equals(orgId)) {
            throw new Membership.RuleException(Membership.RuleCode.CYCLE, "cannot parent to self");
        }
        requireInTenant(nodes, tenantId, newParentId);
        // 从新父向上回溯祖先链，若遇到本节点或已有坏环则拒绝
        Set<String> seen = new HashSet<>();
        String cursor = newParentId;
        while (cursor != null) {
            if (cursor.equals(orgId)) {
                throw new Membership.RuleException(Membership.RuleCode.CYCLE, "move would create cycle");
            }
            if (!seen.add(cursor)) {
                throw new Membership.RuleException(Membership.RuleCode.CYCLE, "existing cycle detected");
            }
            Node current = nodes.get(cursor);
            cursor = current == null ? null : current.parentId();
        }
        return new Node(node.orgId(), node.tenantId(), newParentId, node.name(), node.version() + 1);
    }

    /** 返回某节点的全部后代（不含自身），结果按标识有序；部门移动后集合随最新父链变化。 */
    public static Set<String> descendants(Map<String, Node> nodes, String tenantId, String rootId) {
        requireInTenant(nodes, tenantId, rootId);
        Set<String> result = new TreeSet<>();
        Deque<String> queue = new ArrayDeque<>();
        queue.add(rootId);
        while (!queue.isEmpty()) {
            String current = queue.poll();
            for (Node node : nodes.values()) {
                if (tenantId.equals(node.tenantId()) && current.equals(node.parentId()) && result.add(node.orgId())) {
                    queue.add(node.orgId());
                }
            }
        }
        return result;
    }

    /** 返回包含自身的子树集合。 */
    public static Set<String> subtree(Map<String, Node> nodes, String tenantId, String rootId) {
        Set<String> result = new TreeSet<>(descendants(nodes, tenantId, rootId));
        result.add(rootId);
        return result;
    }

    /** 校验节点存在且属于指定租户；不存在 NOT_FOUND，属于其他租户 CROSS_TENANT。 */
    public static Node requireInTenant(Map<String, Node> nodes, String tenantId, String orgId) {
        Node node = nodes.get(orgId);
        if (node == null) {
            throw new Membership.RuleException(Membership.RuleCode.NOT_FOUND, "org not found");
        }
        if (!tenantId.equals(node.tenantId())) {
            throw new Membership.RuleException(Membership.RuleCode.CROSS_TENANT, "org belongs to another tenant");
        }
        return node;
    }

    /** 以父节点映射快速构建测试或内存视图。 */
    public static Map<String, Node> index(List<Node> nodes) {
        Map<String, Node> map = new LinkedHashMap<>();
        for (Node node : nodes) {
            map.put(node.orgId(), node);
        }
        return map;
    }

    /** 返回新的节点映射（替换被移动节点），不修改入参。 */
    public static Map<String, Node> withMoved(Map<String, Node> nodes, Node moved) {
        Map<String, Node> copy = new LinkedHashMap<>(nodes);
        copy.put(moved.orgId(), moved);
        return copy;
    }

    /** 简单列表视图，便于日志与测试断言。 */
    public static List<Node> list(Map<String, Node> nodes, String tenantId) {
        List<Node> list = new ArrayList<>();
        for (Node node : nodes.values()) {
            if (tenantId.equals(node.tenantId())) {
                list.add(node);
            }
        }
        return list;
    }
}
