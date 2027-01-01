package hh.settings.domain;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * BC-005 分层参数与功能开关聚合（S02）。
 *
 * <p>模型以租户 + 产品为边界，保存不可变修订历史、只追加的审计记录与发布快照。
 * 生效优先级固定为 APP（租户产品覆盖）> TENANT（租户覆盖）> DEFAULT（默认值）；
 * 历史只追加：删除覆盖、回退或恢复都生成更高版本，不覆写旧修订。
 * 不变量：拒绝旧版本覆盖、跨租户编辑、明文凭据、类型错误与无权限写入。</p>
 */
public final class SettingHistory {
    /** 配置层级：租户产品覆盖 > 租户覆盖 > 默认值。 */
    public enum Layer { DEFAULT, TENANT, APP }

    /** 参数值类型；写入前必须完成类型校验。 */
    public enum ValueType { STRING, BOOL, INT }

    /** 命令模式：预览不改状态，应用追加修订，恢复由 restore 处理。 */
    public enum Mode { PREVIEW, APPLY, RESTORE }

    private static final List<String> SECRET_KEY_MARKERS = List.of(
            "password", "passwd", "secret", "token", "credential",
            "private_key", "privatekey", "api_key", "apikey", "access_key", "client_secret");
    private static final Pattern KEY_PATTERN = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._-]{0,119}");
    private static final Pattern URL_CREDENTIAL = Pattern.compile("(?i)[a-z][a-z0-9+.-]*://[^/\\s]+:[^/\\s]+@");
    private static final Pattern BEARER = Pattern.compile("(?i)^(bearer|basic)\\s+\\S+.*");

    /** 调用者身份：权限由上游认证与配置授权提供，领域层不信任普通客户端自述的管理能力。 */
    public record Actor(String tenantId, boolean canRead, boolean canManage) {
        public static Actor admin(String tenantId) {
            return new Actor(tenantId, true, true);
        }

        public static Actor reader(String tenantId) {
            return new Actor(tenantId, true, false);
        }

        public static Actor client(String tenantId) {
            return new Actor(tenantId, true, false);
        }
    }

    /** 历史条目；removed 表示删除覆盖的墓碑修订，旧修订仍保留。 */
    public record HistoryItem(long revision, Layer layer, ValueType type, String value, boolean removed, String action) {}

    /** 读取结果：实际生效值、类型、来源层级、当前发布版本与历史。 */
    public record EffectiveValue(String key, String value, ValueType type, String source, long version,
                                 List<HistoryItem> history) {
        public EffectiveValue {
            history = List.copyOf(history);
        }
    }

    /** 变更结果：previous/next 便于管理页在提交前后核对差异。 */
    public record ChangeResult(long version, boolean preview, String previous, String next, String source,
                               ValueType type, List<HistoryItem> history) {
        public ChangeResult {
            history = List.copyOf(history);
        }
    }

    /** 只追加审计记录：记录操作租户、动作、键、层级与前后值。 */
    public record AuditEntry(long version, String actorTenantId, String action, String key, Layer layer,
                             String previous, String next) {}

    /** 不可变发布快照：多个只读实例读取同一快照时得到相同版本与值。 */
    public record PublishedSnapshot(long version, String tenantId, String appId, Map<String, EffectiveValue> values) {
        public PublishedSnapshot {
            values = Collections.unmodifiableMap(new LinkedHashMap<>(values));
        }

        public long version() {
            return version;
        }

        public Optional<EffectiveValue> read(String key) {
            return Optional.ofNullable(values.get(key));
        }
    }

    /** 只读快照读取器；不同实例之间共享同一发布版本，不随后续写入变化。 */
    public static final class SnapshotReader {
        private final PublishedSnapshot snapshot;

        private SnapshotReader(PublishedSnapshot snapshot) {
            this.snapshot = snapshot;
        }

        public long version() {
            return snapshot.version();
        }

        public Optional<EffectiveValue> read(String key) {
            return snapshot.read(key);
        }
    }

    /** 领域拒绝异常；reason 为稳定机器可读原因码。 */
    public static final class SettingException extends RuntimeException {
        private final String reason;

        public SettingException(String reason, String message) {
            super(message);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    private record Scope(String key, Layer layer) {}

    private record Revision(long revision, String key, Layer layer, ValueType type, String value,
                            boolean removed, String action) {}

    private final String tenantId;
    private final String appId;
    private long version;
    private final List<Revision> revisions = new ArrayList<>();
    private final Map<Scope, Revision> current = new LinkedHashMap<>();
    private final Map<String, ValueType> keyTypes = new LinkedHashMap<>();
    private final List<AuditEntry> audit = new ArrayList<>();

    private SettingHistory(String tenantId, String appId) {
        this.tenantId = tenantId;
        this.appId = appId;
    }

    /** 打开指定租户与产品的配置聚合并绑定边界。 */
    public static SettingHistory open(String tenantId, String appId) {
        if (tenantId == null || tenantId.isBlank()) throw new SettingException("TENANT_REQUIRED", "租户不能为空");
        if (appId == null || appId.isBlank()) throw new SettingException("APP_REQUIRED", "产品不能为空");
        return new SettingHistory(tenantId.trim(), appId.trim());
    }

    public String tenantId() {
        return tenantId;
    }

    public String appId() {
        return appId;
    }

    public long version() {
        return version;
    }

    /** 读取当前生效值；调用者必须具备配置读取权限且不能跨租户。 */
    public EffectiveValue read(Actor actor, String key) {
        requireRead(actor);
        String normalizedKey = normalizeKey(key);
        Revision revision = resolveCurrent(normalizedKey);
        if (revision == null) throw new SettingException("KEY_NOT_FOUND", "配置不存在：" + normalizedKey);
        return toEffective(normalizedKey, revision, version);
    }

    /**
     * 变更预览或应用：类型校验通过后才追加修订；预览不改版本、历史与审计。
     * expected_version 用于乐观并发控制，旧版本覆盖一律拒绝。
     */
    public ChangeResult change(Actor actor, String key, Layer layer, ValueType type, String value, Mode mode,
                               Long expectedVersion) {
        requireManage(actor);
        if (mode == null || mode == Mode.RESTORE) throw new SettingException("INVALID_MODE", "change 仅支持 PREVIEW 或 APPLY");
        String normalizedKey = normalizeKey(key);
        if (layer == null) throw new SettingException("INVALID_LAYER", "配置层级不能为空");
        if (type == null) throw new SettingException("INVALID_TYPE", "配置类型不能为空");
        if (expectedVersion != null && expectedVersion != version) {
            throw new SettingException("VERSION_CONFLICT", "配置版本冲突");
        }
        if (mode == Mode.APPLY && expectedVersion == null) {
            throw new SettingException("VERSION_REQUIRED", "应用变更必须提供 expected_version");
        }
        ValueType knownType = keyTypes.get(normalizedKey);
        if (knownType != null && knownType != type) {
            throw new SettingException("TYPE_MISMATCH", "配置类型不匹配：" + knownType);
        }
        if (layer != Layer.DEFAULT && latestActive(normalizedKey, Layer.DEFAULT) == null) {
            throw new SettingException("DEFAULT_REQUIRED", "覆盖变更前必须定义默认值");
        }
        String normalizedValue = normalizeValue(type, value);
        ensureNotSecret(normalizedKey, normalizedValue);

        Revision candidate = new Revision(version + 1, normalizedKey, layer, type, normalizedValue, false,
                mode == Mode.APPLY ? "APPLY" : "PREVIEW");
        EffectiveValue before = toEffective(normalizedKey, resolveCurrent(normalizedKey), version);
        Revision nextRevision = previewRevision(normalizedKey, layer, candidate);
        EffectiveValue afterPreview = toEffective(normalizedKey, nextRevision, version);

        if (mode == Mode.PREVIEW) {
            return new ChangeResult(version, true, before == null ? null : before.value(),
                    afterPreview == null ? null : afterPreview.value(),
                    afterPreview == null ? null : afterPreview.source(), type, history(normalizedKey));
        }

        version += 1;
        Revision applied = new Revision(version, normalizedKey, layer, type, normalizedValue, false, "APPLY");
        revisions.add(applied);
        current.put(new Scope(normalizedKey, layer), applied);
        keyTypes.putIfAbsent(normalizedKey, type);
        EffectiveValue after = toEffective(normalizedKey, resolveCurrent(normalizedKey), version);
        audit.add(new AuditEntry(version, actor.tenantId(), "APPLY", normalizedKey, layer,
                before == null ? null : before.value(), after == null ? null : after.value()));
        return new ChangeResult(version, false, before == null ? null : before.value(),
                after == null ? null : after.value(), after == null ? null : after.source(), type,
                history(normalizedKey));
    }

    /**
     * 删除租户或产品覆盖：追加墓碑修订并生成更高版本，实际值自动回退到较低层级。
     */
    public ChangeResult removeOverride(Actor actor, String key, Layer layer, long expectedVersion) {
        requireManage(actor);
        String normalizedKey = normalizeKey(key);
        if (layer == null || layer == Layer.DEFAULT) {
            throw new SettingException("INVALID_LAYER", "只能删除 TENANT 或 APP 覆盖");
        }
        if (expectedVersion != version) throw new SettingException("VERSION_CONFLICT", "配置版本冲突");
        Revision existing = latestActive(normalizedKey, layer);
        if (existing == null) throw new SettingException("OVERRIDE_NOT_FOUND", "覆盖不存在");
        EffectiveValue before = toEffective(normalizedKey, resolveCurrent(normalizedKey), version);
        version += 1;
        Revision tombstone = new Revision(version, normalizedKey, layer, existing.type(), null, true, "REMOVE");
        revisions.add(tombstone);
        current.remove(new Scope(normalizedKey, layer));
        EffectiveValue after = toEffective(normalizedKey, resolveCurrent(normalizedKey), version);
        audit.add(new AuditEntry(version, actor.tenantId(), "REMOVE", normalizedKey, layer,
                before == null ? null : before.value(), after == null ? null : after.value()));
        return new ChangeResult(version, false, before == null ? null : before.value(),
                after == null ? null : after.value(), after == null ? null : after.source(), existing.type(),
                history(normalizedKey));
    }

    /**
     * 恢复到指定历史修订：按该版本状态追加更高版本，旧修订和旧历史保持不变。
     */
    public long restore(Actor actor, long targetRevision, long expectedVersion) {
        requireManage(actor);
        if (expectedVersion != version) throw new SettingException("VERSION_CONFLICT", "配置版本冲突");
        if (targetRevision < 1 || targetRevision > version) {
            throw new SettingException("REVISION_NOT_FOUND", "历史修订不存在");
        }
        Map<Scope, Revision> target = replayTo(targetRevision);
        Set<Scope> scopes = new LinkedHashSet<>();
        scopes.addAll(current.keySet());
        scopes.addAll(target.keySet());
        version += 1;
        for (Scope scope : scopes) {
            Revision targetRevisionEntry = target.get(scope);
            Revision currentEntry = current.get(scope);
            boolean same = Objects.equals(valueOf(targetRevisionEntry), valueOf(currentEntry));
            if (same) continue;
            Revision restored;
            if (targetRevisionEntry == null) {
                restored = new Revision(version, scope.key(), scope.layer(),
                        currentEntry.type(), null, true, "RESTORE");
                current.remove(scope);
            } else {
                restored = new Revision(version, scope.key(), scope.layer(), targetRevisionEntry.type(),
                        targetRevisionEntry.removed() ? null : targetRevisionEntry.value(),
                        targetRevisionEntry.removed(), "RESTORE");
                if (restored.removed()) current.remove(scope);
                else current.put(scope, restored);
            }
            revisions.add(restored);
        }
        audit.add(new AuditEntry(version, actor.tenantId(), "RESTORE", "*", null,
                "v" + targetRevision, "v" + version));
        return version;
    }

    /** 解析指定历史版本当时的生效值，用于审计旧版本仍可解析。 */
    public EffectiveValue resolveAt(String key, long atVersion) {
        String normalizedKey = normalizeKey(key);
        if (atVersion < 1 || atVersion > version) throw new SettingException("REVISION_NOT_FOUND", "历史修订不存在");
        Map<Scope, Revision> state = replayTo(atVersion);
        Revision revision = resolveFrom(state, normalizedKey);
        if (revision == null) throw new SettingException("KEY_NOT_FOUND", "配置不存在：" + normalizedKey);
        return toEffective(normalizedKey, revision, atVersion);
    }

    /** 某键的完整历史，包含覆盖、删除墓碑和恢复生成的修订。 */
    public List<HistoryItem> history(String key) {
        String normalizedKey = normalizeKey(key);
        List<HistoryItem> items = new ArrayList<>();
        for (Revision revision : revisions) {
            if (revision.key().equals(normalizedKey)) {
                items.add(new HistoryItem(revision.revision(), revision.layer(), revision.type(),
                        revision.value(), revision.removed(), revision.action()));
            }
        }
        return List.copyOf(items);
    }

    /** 只追加审计轨迹；预览不记入审计。 */
    public List<AuditEntry> auditTrail() {
        return List.copyOf(audit);
    }

    /** 发布不可变快照，后续写入不会改变已发布快照。 */
    public PublishedSnapshot publish() {
        Map<String, EffectiveValue> values = new LinkedHashMap<>();
        for (String key : keyTypes.keySet()) {
            Revision revision = resolveCurrent(key);
            if (revision != null) values.put(key, toEffective(key, revision, version));
        }
        return new PublishedSnapshot(version, tenantId, appId, values);
    }

    /** 创建共享当前发布版本的独立只读读取器。 */
    public SnapshotReader newReader() {
        return new SnapshotReader(publish());
    }

    private void requireRead(Actor actor) {
        if (actor == null || actor.tenantId() == null || actor.tenantId().isBlank()) {
            throw new SettingException("FORBIDDEN", "缺少配置读取身份");
        }
        if (!tenantId.equals(actor.tenantId())) throw new SettingException("CROSS_TENANT", "不能跨租户读取配置");
        if (!actor.canRead()) throw new SettingException("FORBIDDEN", "无配置读取权限");
    }

    private void requireManage(Actor actor) {
        if (actor == null || actor.tenantId() == null || actor.tenantId().isBlank()) {
            throw new SettingException("FORBIDDEN", "缺少配置管理身份");
        }
        if (!tenantId.equals(actor.tenantId())) throw new SettingException("CROSS_TENANT", "不能跨租户编辑配置");
        if (!actor.canManage()) throw new SettingException("FORBIDDEN", "普通客户端无配置管理权限");
    }

    private static String normalizeKey(String key) {
        if (key == null) throw new SettingException("INVALID_KEY", "配置键不能为空");
        String normalized = key.trim();
        if (!KEY_PATTERN.matcher(normalized).matches()) {
            throw new SettingException("INVALID_KEY", "配置键格式非法");
        }
        return normalized;
    }

    private static String normalizeValue(ValueType type, String value) {
        if (value == null || value.isBlank()) throw new SettingException("INVALID_VALUE", "配置值不能为空");
        String normalized = value.trim();
        return switch (type) {
            case STRING -> normalized;
            case BOOL -> {
                if (!normalized.equalsIgnoreCase("true") && !normalized.equalsIgnoreCase("false")) {
                    throw new SettingException("INVALID_VALUE", "布尔配置只接受 true 或 false");
                }
                yield normalized.toLowerCase();
            }
            case INT -> {
                try {
                    yield Long.toString(Long.parseLong(normalized));
                } catch (NumberFormatException error) {
                    throw new SettingException("INVALID_VALUE", "整数配置格式非法");
                }
            }
        };
    }

    /** 拒绝在参数键或值中保存明文凭据、Bearer/Basic 令牌或带口令的连接串。 */
    private static void ensureNotSecret(String key, String value) {
        String lowerKey = key.toLowerCase();
        for (String marker : SECRET_KEY_MARKERS) {
            if (lowerKey.contains(marker)) throw new SettingException("SECRET_FORBIDDEN", "配置键禁止保存秘密");
        }
        String upperValue = value.toUpperCase();
        if (upperValue.contains("BEGIN PRIVATE KEY") || upperValue.contains("BEGIN RSA PRIVATE KEY")
                || BEARER.matcher(value).matches() || URL_CREDENTIAL.matcher(value).find()) {
            throw new SettingException("SECRET_FORBIDDEN", "配置值禁止包含明文凭据");
        }
    }

    private Revision latestActive(String key, Layer layer) {
        Revision revision = current.get(new Scope(key, layer));
        return revision == null || revision.removed() ? null : revision;
    }

    private Revision resolveCurrent(String key) {
        return resolveFrom(current, key);
    }

    /** 读取优先级固定为 APP > TENANT > DEFAULT。 */
    private static Revision resolveFrom(Map<Scope, Revision> state, String key) {
        for (Layer layer : List.of(Layer.APP, Layer.TENANT, Layer.DEFAULT)) {
            Revision revision = state.get(new Scope(key, layer));
            if (revision != null && !revision.removed()) return revision;
        }
        return null;
    }

    /** 计算候选修订插入后的实际生效层级，供预览与提交前对比。 */
    private Revision previewRevision(String key, Layer layer, Revision candidate) {
        for (Layer currentLayer : List.of(Layer.APP, Layer.TENANT, Layer.DEFAULT)) {
            Revision revision = currentLayer == layer ? candidate : latestActive(key, currentLayer);
            if (revision != null && !revision.removed()) return revision;
        }
        return null;
    }

    private EffectiveValue toEffective(String key, Revision revision, long atVersion) {
        if (revision == null) return null;
        return new EffectiveValue(key, revision.value(), revision.type(), revision.layer().name(),
                atVersion, history(key));
    }

    private Map<Scope, Revision> replayTo(long atVersion) {
        Map<Scope, Revision> state = new LinkedHashMap<>();
        for (Revision revision : revisions) {
            if (revision.revision() > atVersion) break;
            Scope scope = new Scope(revision.key(), revision.layer());
            if (revision.removed()) state.remove(scope);
            else state.put(scope, revision);
        }
        return state;
    }

    private static String valueOf(Revision revision) {
        if (revision == null || revision.removed()) return null;
        return revision.key() + "|" + revision.layer() + "|" + revision.type() + "|" + revision.value();
    }
}
