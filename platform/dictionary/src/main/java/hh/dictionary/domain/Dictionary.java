package hh.dictionary.domain;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;

/**
 * BC-005 租户级数据字典聚合：类型/条目/排序/启停/历史标签。
 * 不变量：历史只追加；按租户与产品隔离；未知类型、重复编码、越权写入和旧版本写入拒绝。
 */
public final class Dictionary {
    public static final java.util.Set<String> KNOWN_KINDS = java.util.Set.of("status", "gender", "level", "category");

    public record Item(String code, String label, int ordinal, boolean enabled) {}

    public record HistoryItem(long revision, Item item) {}

    public static final class DictionaryException extends RuntimeException {
        private final String reason;

        public DictionaryException(String reason, String message) {
            super(message);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    private record Versioned(long revision, Item item) {}

    private final String tenantId;
    private final String appId;
    private final String kind;
    private final Map<String, List<Versioned>> items = new LinkedHashMap<>();
    private final List<Long> revisions = new ArrayList<>();
    private long revision;
    private List<Versioned> snapshot = List.of();

    private Dictionary(String tenantId, String appId, String kind) {
        this.tenantId = tenantId;
        this.appId = appId;
        this.kind = kind;
    }

    /** 仅允许已知类型并绑定租户与产品上下文。 */
    public static Dictionary of(String tenantId, String appId, String kind) {
        if (tenantId == null || tenantId.isBlank()) throw new DictionaryException("TENANT_REQUIRED", "租户不能为空");
        if (appId == null || appId.isBlank()) throw new DictionaryException("APP_REQUIRED", "应用不能为空");
        if (!KNOWN_KINDS.contains(kind)) throw new DictionaryException("UNKNOWN_KIND", "未知字典类型：" + kind);
        return new Dictionary(tenantId, appId, kind);
    }

    public String tenantId() {
        return tenantId;
    }

    public String appId() {
        return appId;
    }

    public String kind() {
        return kind;
    }

    public long revision() {
        return revision;
    }

    /** 批量查询当前启用项，按排序号与编码排序；停用项不出现在新选择列表。 */
    public List<Item> options() {
        Map<String, Item> current = new TreeMap<>();
        for (Map.Entry<String, List<Versioned>> entry : items.entrySet()) {
            Item item = entry.getValue().get(entry.getValue().size() - 1).item();
            if (item.enabled()) current.put(entry.getKey(), item);
        }
        List<Item> result = new ArrayList<>(current.values());
        result.sort(java.util.Comparator.comparingInt(Item::ordinal).thenComparing(Item::code));
        return List.copyOf(result);
    }

    /** 解析标签；禁用后旧记录仍可解析历史版本或当前已保存标签。 */
    public Optional<String> resolveLabel(String code) {
        List<Versioned> versions = items.get(code);
        if (versions == null || versions.isEmpty()) return Optional.empty();
        return Optional.of(versions.get(versions.size() - 1).item().label());
    }

    public Optional<String> resolveLabelAt(String code, long atRevision) {
        List<Versioned> versions = items.get(code);
        if (versions == null) return Optional.empty();
        String label = null;
        for (Versioned version : versions) {
            if (version.revision() <= atRevision) label = version.item().label();
            else break;
        }
        return Optional.ofNullable(label);
    }

    public List<HistoryItem> history(String code) {
        List<Versioned> versions = items.get(code);
        if (versions == null) return List.of();
        return versions.stream().map(v -> new HistoryItem(v.revision(), v.item())).toList();
    }

    /**
     * 新增或修订条目：校验操作租户、类型、重复编码与 expectedVersion；
     * 成功后只追加新版本，不删除历史标签。
     */
    public long revise(String actorTenantId, String code, String label, int ordinal, boolean enabled, long expectedVersion) {
        ensureTenant(actorTenantId);
        if (expectedVersion != revision) throw new DictionaryException("VERSION_CONFLICT", "字典版本冲突");
        if (code == null || code.isBlank()) throw new DictionaryException("INVALID_CODE", "条目编码不能为空");
        if (label == null || label.isBlank()) throw new DictionaryException("INVALID_LABEL", "条目标签不能为空");
        if (ordinal < 0) throw new DictionaryException("INVALID_ORDINAL", "排序号不能为负");
        String normalized = code.trim();
        for (String existing : items.keySet()) {
            if (!existing.equals(normalized) && existing.equalsIgnoreCase(normalized)) {
                throw new DictionaryException("DUPLICATE_CODE", "重复编码：" + code);
            }
        }
        revision += 1;
        revisions.add(revision);
        Item item = new Item(normalized, label.trim(), ordinal, enabled);
        items.computeIfAbsent(normalized, key -> new ArrayList<>()).add(new Versioned(revision, item));
        snapshot = snapshotOfCurrent();
        return revision;
    }

    /** 恢复到指定历史版本：追加新修订，历史不被改写。 */
    public long restore(String actorTenantId, long targetRevision, long expectedVersion) {
        ensureTenant(actorTenantId);
        if (expectedVersion != revision) throw new DictionaryException("VERSION_CONFLICT", "字典版本冲突");
        if (targetRevision < 1 || targetRevision > revision) throw new DictionaryException("REVISION_NOT_FOUND", "历史版本不存在");
        Map<String, Item> restored = new LinkedHashMap<>();
        for (Map.Entry<String, List<Versioned>> entry : items.entrySet()) {
            String code = null;
            Item item = null;
            for (Versioned version : entry.getValue()) {
                if (version.revision() <= targetRevision) {
                    code = entry.getKey();
                    item = version.item();
                }
            }
            if (code != null && item != null) restored.put(code, item);
        }
        revision += 1;
        revisions.add(revision);
        for (Map.Entry<String, Item> entry : restored.entrySet()) {
            items.computeIfAbsent(entry.getKey(), key -> new ArrayList<>()).add(new Versioned(revision, entry.getValue()));
        }
        snapshot = snapshotOfCurrent();
        return revision;
    }

    private void ensureTenant(String actorTenantId) {
        if (actorTenantId == null || !actorTenantId.equals(tenantId)) {
            throw new DictionaryException("CROSS_TENANT", "不能跨租户写入字典");
        }
    }

    private List<Versioned> snapshotOfCurrent() {
        List<Versioned> copy = new ArrayList<>();
        for (List<Versioned> versions : items.values()) {
            copy.add(versions.get(versions.size() - 1));
        }
        return List.copyOf(copy);
    }

    /** 缓存键按租户、产品、类型和版本隔离，禁止跨租户串读。 */
    public static String cacheKey(String tenantId, String appId, String kind, long revision) {
        return tenantId + "|" + appId + "|" + kind + "|v" + revision;
    }

    public String cacheKey() {
        return cacheKey(tenantId, appId, kind, revision);
    }

    public boolean isEnabled(String code) {
        List<Versioned> versions = items.get(code);
        if (versions == null || versions.isEmpty()) return false;
        return versions.get(versions.size() - 1).item().enabled();
    }
}
