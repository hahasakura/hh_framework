package hh.catalog.application;

import hh.catalog.domain.Application;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * P04 BC-001 应用登记应用服务：产品开通、入口/客户端映射、登录模式与可信入口、资源目录同步（预览/幂等/回执/删除影响）、
 * 授权候选视图与代次绑定、退出意图与影响端口。
 *
 * <p>PREVIEW 只写预览记录、不改目录；APPLY 必须携带与预览绑定的 preview_ref 与 manifest_digest，校验主体、内容、到期、
 * 版本与目录代次后在同一事务内提交目录变更、目录版本、预览消费与幂等回执；显式删除存在授权影响时整批阻止；
 * 关闭产品提升目录代次并使旧绑定失效，重试与重复恢复均幂等无重复。策略不放宽：回调冲突/池越界/未知功能/方法失配拒绝。
 */
public final class CatalogService {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");
    private static final Pattern KEY = Pattern.compile("^[A-Za-z0-9_.:-]{1,64}$");
    private static final Set<String> TABLES = Set.of("app", "client_policy", "resource", "resource_grant",
            "resource_preview", "sync_receipt", "exit_intent");
    private static final Duration PREVIEW_TTL = Duration.ofMinutes(10);
    private static final Duration CLOCK_SKEW_TOLERANCE = Duration.ofSeconds(30);

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;

    private CatalogService(String jdbcUrl, String user, String password, String schema) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "jdbc credentials required");
        }
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
    }

    public static CatalogService of(String jdbcUrl, String user, String password, String schema) {
        return new CatalogService(jdbcUrl, user, password, schema);
    }

    // ---------- 对外类型 ----------

    public enum ErrorCode {
        INVALID_INPUT, UNAUTHORIZED, RESOURCES_HIDDEN, APP_NOT_FOUND, APP_DISABLED, VERSION_CONFLICT,
        CALLBACK_CONFLICT, POOL_NOT_ALLOWED, CALLBACK_INVALID, GRANT_NOT_ALLOWED, UNTRUSTED_ENTRY,
        UNKNOWN_FEATURE, METHOD_MISMATCH, UNBOUND_INTERFACE, IMPLICIT_DELETE, BATCH_LIMIT_EXCEEDED,
        PREVIEW_BINDING_REQUIRED, PREVIEW_NOT_FOUND, PREVIEW_SUBJECT_MISMATCH, PREVIEW_CONTENT_MISMATCH,
        PREVIEW_EXPIRED, PREVIEW_CANCELLED, PREVIEW_ALREADY_USED, PREVIEW_STALE_GENERATION,
        PREVIEW_CLOCK_SKEW, REQUEST_KEY_CONFLICT, DELETE_HAS_IMPACT, STALE_GENERATION, RESOURCE_NOT_FOUND,
        NOT_FOUND, PREVIEW_FORBIDDEN, ENTRY_AMBIGUOUS
    }

    public static final class CatalogException extends RuntimeException {
        private final ErrorCode errorCode;

        public CatalogException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    public record Caller(String id, String tenantId, Set<String> actions) {
        public static Caller manage(String id, String tenantId) {
            return new Caller(id, tenantId, Set.of("catalog:manage"));
        }

        public static Caller viewer(String id, String tenantId) {
            return new Caller(id, tenantId, Set.of("resource:view"));
        }

        public static Caller with(String id, String tenantId, String... actions) {
            return new Caller(id, tenantId, Set.of(actions));
        }
    }

    public record ProductSpec(String appId, String name, String ownerId, String tenantId, List<String> pools) {
    }

    public record ImportResult(int created, int updated, int unchanged) {
    }

    public record AppView(String appId, String name, String ownerId, String tenantId, List<String> pools,
                          String mode, List<String> trustedEntries, boolean enabled, long version, long generation,
                          List<Application.ClientPolicy> clients) {
    }

    public record SaveResult(String appId, long version, String status) {
    }

    public record ResourceItem(String id, String kind, String name, String parentId, String httpMethod,
                               String path, boolean candidate) {
    }

    public record ResourcesView(List<ResourceItem> items, long version, long generation) {
    }

    public record SyncRequest(String requestKey, String appId, String mode,
                              List<Application.ResourceInput> entries, List<String> removed, Long expectedVersion,
                              String manifestDigest, String previewRef) {
    }

    public record SyncResult(String mode, String status, List<String> added, List<String> removed,
                             List<String> changed, List<String> blocked, int affectedGrants, long version,
                             long generation, String manifestDigest, String previewRef, Instant expiresAt) {
    }

    public record GrantBinding(String bindingId, String appId, String resourceId, String grantee, long generation) {
    }

    public record BindingStatus(boolean valid, String reason, long bindingGeneration, long currentGeneration) {
    }

    public record ExitImpact(String intentId, String appId, int affectedClients, int affectedResources,
                             int affectedGrants, long generation) {
    }

    /** 退出意图与影响端口契约：关闭/恢复时向会话、授权与下游模块通告受影响范围。 */
    public interface ExitIntentPort {
        ExitImpact onExit(String appId, long generation, Instant at);
    }

    public record LoginResolution(String mode, String entryUrl, long generation) {
    }

    /**
     * 入口公开只读视图：供内部网关按 entryId 解析应用入口归属（应用、租户、启用状态与允许池）。
     * 不包含回调白名单、客户端机密或授权码等敏感字段。
     */
    public record EntryView(String entryId, String env, String appId, String tenantId, boolean enabled,
                            String clientId, String kind, List<String> pools) {
    }

    // ---------- 产品与入口登记 ----------

    /** 产品清单导入（幂等）：相同清单重复导入无新增；变更才提升版本；既有入口/客户端与授权保持原样。 */
    public ImportResult importProducts(List<ProductSpec> specs, Caller caller, Instant now) {
        requireAnyManage(caller);
        if (specs == null || specs.isEmpty()) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "specs required");
        }
        return tx(connection -> {
            int created = 0;
            int updated = 0;
            int unchanged = 0;
            List<ProductSpec> sorted = new ArrayList<>(specs);
            sorted.sort((a, b) -> a.appId().compareTo(b.appId()));
            for (ProductSpec spec : sorted) {
                if (spec.appId() == null || spec.appId().isBlank() || spec.name() == null
                        || spec.name().isBlank() || spec.ownerId() == null || spec.ownerId().isBlank()
                        || spec.tenantId() == null || spec.tenantId().isBlank() || spec.pools() == null
                        || spec.pools().isEmpty()) {
                    throw new CatalogException(ErrorCode.INVALID_INPUT, "invalid product spec");
                }
                if (!caller.tenantId().isEmpty() && !caller.tenantId().equals(spec.tenantId())) {
                    throw new CatalogException(ErrorCode.UNAUTHORIZED, "tenant mismatch");
                }
                for (String pool : spec.pools()) {
                    if (pool == null || pool.isBlank()) {
                        throw new CatalogException(ErrorCode.INVALID_INPUT, "invalid pool");
                    }
                }
                Row existing = selectApp(connection, spec.appId(), false);
                if (existing == null) {
                    try (PreparedStatement insert = connection.prepareStatement(
                            "INSERT INTO " + t("app") + " (app_id, name, owner_id, tenant_id, pools, mode, trusted_entries, "
                                    + "enabled, version, generation, created_at, updated_at) "
                                    + "VALUES (?, ?, ?, ?, ?, 'DEFAULT', '', true, 1, 1, ?, ?)")) {
                        insert.setString(1, spec.appId());
                        insert.setString(2, spec.name());
                        insert.setString(3, spec.ownerId());
                        insert.setString(4, spec.tenantId());
                        insert.setString(5, join(spec.pools()));
                        insert.setTimestamp(6, Timestamp.from(now));
                        insert.setTimestamp(7, Timestamp.from(now));
                        insert.executeUpdate();
                    }
                    created++;
                } else if (existing.name.equals(spec.name()) && existing.ownerId.equals(spec.ownerId())
                        && existing.tenantId.equals(spec.tenantId())
                        && existing.pools.equals(new ArrayList<>(spec.pools()))) {
                    unchanged++;
                } else {
                    try (PreparedStatement update = connection.prepareStatement(
                            "UPDATE " + t("app") + " SET name = ?, owner_id = ?, pools = ?, version = version + 1, "
                                    + "updated_at = ? WHERE app_id = ?")) {
                        update.setString(1, spec.name());
                        update.setString(2, spec.ownerId());
                        update.setString(3, join(spec.pools()));
                        update.setTimestamp(4, Timestamp.from(now));
                        update.setString(5, spec.appId());
                        update.executeUpdate();
                    }
                    updated++;
                }
            }
            return new ImportResult(created, updated, unchanged);
        });
    }

    /** 登记入口与客户端映射（API-020 等价）：校验池子集、回调冲突、授权类型与版本 CAS。 */
    public SaveResult saveClient(String appId, String name, String ownerId, String tenantId, List<String> pools,
                                 Application.ClientPolicy policy, Long expectedVersion, Caller caller, Instant now) {
        requireManage(caller);
        if (caller.tenantId().isEmpty() || !caller.tenantId().equals(tenantId)) {
            throw new CatalogException(ErrorCode.UNAUTHORIZED, "tenant mismatch");
        }
        return tx(connection -> {
            Row app = selectApp(connection, appId, true);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            if (expectedVersion == null || expectedVersion != app.version) {
                throw new CatalogException(ErrorCode.VERSION_CONFLICT, "app version conflict");
            }
            if (!app.name.equals(name) || !app.ownerId.equals(ownerId) || !app.pools.equals(pools)) {
                throw new CatalogException(ErrorCode.INVALID_INPUT, "product metadata mismatch");
            }
            Application.App current = toDomainApp(connection, app);
            Application.App updated;
            try {
                updated = Application.register(current, appId, name, ownerId, tenantId, pools, policy);
            } catch (Application.RuleException rule) {
                throw mapDomain(rule);
            }
            long newVersion = app.version + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + t("app") + " SET version = ?, updated_at = ? WHERE app_id = ?")) {
                update.setLong(1, newVersion);
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, appId);
                update.executeUpdate();
            }
            Application.ClientPolicy saved = updated.clients().get(updated.clients().size() - 1);
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + t("client_policy") + " (app_id, env, entry_id, client_id, kind, callbacks, "
                            + "logout_uris, audience, scopes, pool_ids, grants) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")) {
                insert.setString(1, appId);
                insert.setString(2, saved.env());
                insert.setString(3, saved.entryId());
                insert.setString(4, saved.clientId());
                insert.setString(5, saved.kind());
                insert.setString(6, join(saved.callbacks()));
                insert.setString(7, join(saved.logoutUris()));
                insert.setString(8, saved.audience() == null ? "" : saved.audience());
                insert.setString(9, join(saved.scopes()));
                insert.setString(10, join(saved.poolIds()));
                insert.setString(11, join(saved.grants()));
                insert.executeUpdate();
            }
            return new SaveResult(appId, newVersion, app.enabled ? "ACTIVE" : "DISABLED");
        });
    }

    /** 登记登录模式与可信入口版本：DEFAULT/THEME/CUSTOM；可信入口必须为精确 https 地址。 */
    public long setMode(String appId, String mode, List<String> trustedEntries, long expectedVersion, Caller caller,
                        Instant now) {
        requireManage(caller);
        if (mode == null || !Set.of("DEFAULT", "THEME", "CUSTOM").contains(mode)) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "unsupported mode");
        }
        List<String> entries = trustedEntries == null ? List.of() : trustedEntries;
        for (String entry : entries) {
            if (entry == null || !entry.startsWith("https://") || entry.contains("*") || entry.contains(" ")) {
                throw new CatalogException(ErrorCode.INVALID_INPUT, "trusted entry must be exact https url");
            }
        }
        return tx(connection -> {
            Row app = selectApp(connection, appId, true);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            requireTenant(caller, app.tenantId);
            if (expectedVersion != app.version) {
                throw new CatalogException(ErrorCode.VERSION_CONFLICT, "app version conflict");
            }
            if (("THEME".equals(mode) || "CUSTOM".equals(mode)) && entries.isEmpty()) {
                throw new CatalogException(ErrorCode.UNTRUSTED_ENTRY, "trusted entry required for " + mode);
            }
            long newVersion = app.version + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + t("app") + " SET mode = ?, trusted_entries = ?, version = ?, updated_at = ? "
                            + "WHERE app_id = ?")) {
                update.setString(1, mode);
                update.setString(2, join(new LinkedHashSet<>(entries).stream().toList()));
                update.setLong(3, newVersion);
                update.setTimestamp(4, Timestamp.from(now));
                update.setString(5, appId);
                update.executeUpdate();
            }
            return newVersion;
        });
    }

    /** 解析登录入口：未启用产品关闭；THEME/CUSTOM 仅允许已登记可信入口，未登记外域拒绝。 */
    public LoginResolution resolveLoginEntry(String appId, String entryUrl, Caller caller) {
        requireRead(caller);
        Row app = tx(connection -> selectApp(connection, appId, false));
        if (app == null) {
            throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
        }
        requireTenant(caller, app.tenantId);
        if (!app.enabled) {
            throw new CatalogException(ErrorCode.APP_DISABLED, "app disabled");
        }
        String mode;
        try {
            mode = Application.resolveTrustedEntry(app.mode, Set.copyOf(app.trustedEntries), entryUrl);
        } catch (Application.RuleException rule) {
            throw mapDomain(rule);
        }
        return new LoginResolution(mode, entryUrl, app.generation);
    }

    public List<AppView> listApps(Caller caller) {
        requireRead(caller);
        return tx(connection -> {
            List<AppView> result = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT * FROM " + t("app") + " ORDER BY app_id")) {
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        Row row = mapRow(rs);
                        if (caller.tenantId().isEmpty() || caller.tenantId().equals(row.tenantId)) {
                            result.add(viewOf(toDomainApp(connection, row)));
                        }
                    }
                }
            }
            return result;
        });
    }

    public AppView getApp(String appId, Caller caller) {
        requireRead(caller);
        return tx(connection -> {
            Row row = selectApp(connection, appId, false);
            if (row == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            requireTenant(caller, row.tenantId);
            return viewOf(toDomainApp(connection, row));
        });
    }

    /**
     * 按入口标识公开只读查询入口归属（供 P06 网关权威适配器使用）。
     * 入口跨应用/环境重复登记时失败关闭（ENTRY_AMBIGUOUS），不存在返回 null；不读取或暴露客户端机密。
     */
    public EntryView lookupEntry(String entryId) {
        if (entryId == null || entryId.isBlank() || entryId.length() > 128) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "entryId required");
        }
        return tx(connection -> {
            List<EntryView> found = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT cp.entry_id, cp.env, cp.app_id, a.tenant_id, a.enabled, cp.client_id, cp.kind, cp.pool_ids "
                            + "FROM " + t("client_policy") + " cp JOIN " + t("app") + " a ON a.app_id = cp.app_id "
                            + "WHERE cp.entry_id = ? ORDER BY cp.app_id, cp.env")) {
                query.setString(1, entryId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        found.add(new EntryView(rs.getString("entry_id"), rs.getString("env"), rs.getString("app_id"),
                                rs.getString("tenant_id"), rs.getBoolean("enabled"), rs.getString("client_id"),
                                rs.getString("kind"), List.copyOf(split(rs.getString("pool_ids")))));
                    }
                }
            }
            if (found.isEmpty()) {
                return null;
            }
            if (found.size() > 1) {
                // 入口标识必须全局唯一，否则网关无法确认应用/租户归属，拒绝猜测
                throw new CatalogException(ErrorCode.ENTRY_AMBIGUOUS, "entry id registered by multiple apps");
            }
            return found.get(0);
        });
    }

    // ---------- 资源目录同步 ----------

    /**
     * 资源目录同步（API-022 等价）：PREVIEW 零业务写并返回绑定预览；APPLY 校验 preview_ref/manifest_digest 绑定、
     * 主体、内容、到期、版本与目录代次后原子提交；显式删除存在授权影响时整批阻止；同键同参重放返回原回执。
     */
    public SyncResult syncResources(SyncRequest req, Caller caller, Instant now) {
        requireManage(caller);
        if (req == null || req.appId() == null || req.appId().isBlank() || req.expectedVersion() == null) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "appId and expectedVersion required");
        }
        if (req.mode() == null || !Set.of("PREVIEW", "APPLY").contains(req.mode())) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "mode must be PREVIEW or APPLY");
        }
        if (req.requestKey() != null && !req.requestKey().isEmpty() && !KEY.matcher(req.requestKey()).matches()) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "invalid request key");
        }
        final String paramsDigest = paramsDigest(req);
        return tx(connection -> {
            Row app = selectApp(connection, req.appId(), true);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            requireTenant(caller, app.tenantId);
            String requestKey = req.requestKey() == null ? "" : req.requestKey();
            if (!requestKey.isEmpty()) {
                ReceiptRow prior = selectReceipt(connection, requestKey);
                if (prior != null) {
                    if (!prior.appId.equals(req.appId()) || !prior.paramsDigest.equals(paramsDigest)) {
                        throw new CatalogException(ErrorCode.REQUEST_KEY_CONFLICT, "request key reused with different params");
                    }
                    return prior.result;
                }
            }
            if (!app.enabled) {
                throw new CatalogException(ErrorCode.APP_DISABLED, "app disabled");
            }
            if ("PREVIEW".equals(req.mode()) && req.expectedVersion() != app.version) {
                throw new CatalogException(ErrorCode.VERSION_CONFLICT, "catalog version conflict");
            }
            if ("PREVIEW".equals(req.mode())) {
                Plan plan = buildPlan(connection, req.appId(), req);
                Application.Diff diff = plan.diff;
                String previewRef = "prv_" + shortId();
                Instant expiresAt = now.plus(PREVIEW_TTL);
                try (PreparedStatement insert = connection.prepareStatement(
                        "INSERT INTO " + t("resource_preview") + " (preview_ref, app_id, subject, expected_version, "
                                + "generation, manifest_digest, added_ids, removed_ids, changed_ids, blocked_ids, "
                                + "affected_grants, inserted_at, expires_at, state) "
                                + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ISSUED')")) {
                    insert.setString(1, previewRef);
                    insert.setString(2, req.appId());
                    insert.setString(3, caller.id());
                    insert.setLong(4, req.expectedVersion());
                    insert.setLong(5, app.generation);
                    insert.setString(6, diff.manifestDigest());
                    insert.setString(7, join(diff.added()));
                    insert.setString(8, join(diff.removed()));
                    insert.setString(9, join(diff.changed()));
                    insert.setString(10, join(plan.blocked));
                    insert.setInt(11, plan.affectedGrants);
                    insert.setTimestamp(12, Timestamp.from(now));
                    insert.setTimestamp(13, Timestamp.from(expiresAt));
                    insert.executeUpdate();
                }
                SyncResult result = new SyncResult("PREVIEW", "PREVIEWED", diff.added(), diff.removed(),
                        diff.changed(), plan.blocked, plan.affectedGrants, app.version, app.generation,
                        diff.manifestDigest(), previewRef, expiresAt);
                if (!requestKey.isEmpty()) {
                    insertReceipt(connection, requestKey, req.appId(), paramsDigest, result, now);
                }
                return result;
            }
            // APPLY：必须绑定预览与清单摘要
            if (req.previewRef() == null || req.previewRef().isBlank() || req.manifestDigest() == null
                    || req.manifestDigest().isBlank()) {
                throw new CatalogException(ErrorCode.PREVIEW_BINDING_REQUIRED, "APPLY requires preview_ref and manifest_digest");
            }
            PreviewRow preview = lockPreview(connection, req.previewRef());
            if (preview == null || !preview.appId.equals(req.appId())) {
                throw new CatalogException(ErrorCode.PREVIEW_NOT_FOUND, "preview not found");
            }
            if (!preview.subject.equals(caller.id())) {
                throw new CatalogException(ErrorCode.PREVIEW_SUBJECT_MISMATCH, "preview bound to another subject");
            }
            if ("CONSUMED".equals(preview.state)) {
                throw new CatalogException(ErrorCode.PREVIEW_ALREADY_USED, "preview already consumed");
            }
            if ("CANCELLED".equals(preview.state)) {
                throw new CatalogException(ErrorCode.PREVIEW_CANCELLED, "preview cancelled");
            }
            if (now.isBefore(preview.insertedAt.minus(CLOCK_SKEW_TOLERANCE))) {
                throw new CatalogException(ErrorCode.PREVIEW_CLOCK_SKEW, "server clock behind preview issue time");
            }
            if (!now.isBefore(preview.expiresAt)) {
                throw new CatalogException(ErrorCode.PREVIEW_EXPIRED, "preview expired");
            }
            if (preview.generation != app.generation) {
                throw new CatalogException(ErrorCode.PREVIEW_STALE_GENERATION, "preview bound to stale generation");
            }
            if (preview.expectedVersion != app.version || req.expectedVersion() != preview.expectedVersion) {
                throw new CatalogException(ErrorCode.VERSION_CONFLICT, "catalog version changed after preview");
            }
            if (!preview.manifestDigest.equals(req.manifestDigest())) {
                throw new CatalogException(ErrorCode.PREVIEW_CONTENT_MISMATCH, "manifest digest mismatch");
            }
            Plan plan = buildPlan(connection, req.appId(), req);
            Application.Diff diff = plan.diff;
            if (!preview.added.equals(diff.added()) || !preview.removed.equals(diff.removed())
                    || !preview.changed.equals(diff.changed()) || !preview.blocked.equals(plan.blocked)) {
                throw new CatalogException(ErrorCode.PREVIEW_CONTENT_MISMATCH, "content changed after preview");
            }
            if (!plan.blocked.isEmpty()) {
                throw new CatalogException(ErrorCode.DELETE_HAS_IMPACT, "explicit delete affects grants: "
                        + join(plan.blocked));
            }
            // 原子应用：显式删除、写入新增/变更（带当前代次）、提升目录版本、消费预览、写回执
            if (!diff.removed().isEmpty()) {
                try (PreparedStatement delete = connection.prepareStatement(
                        "DELETE FROM " + t("resource") + " WHERE app_id = ? AND resource_id = ?")) {
                    for (String removedId : diff.removed()) {
                        delete.setString(1, req.appId());
                        delete.setString(2, removedId);
                        delete.addBatch();
                    }
                    delete.executeBatch();
                }
            }
            try (PreparedStatement upsert = connection.prepareStatement(
                    "INSERT INTO " + t("resource") + " (app_id, resource_id, kind, name, parent_id, http_method, path, "
                            + "candidate, generation) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                            + "ON CONFLICT (app_id, resource_id) DO UPDATE SET name = EXCLUDED.name, "
                            + "parent_id = EXCLUDED.parent_id, http_method = EXCLUDED.http_method, path = EXCLUDED.path, "
                            + "candidate = EXCLUDED.candidate, generation = EXCLUDED.generation")) {
                for (Application.ResourceInput input : req.entries()) {
                    upsert.setString(1, req.appId());
                    upsert.setString(2, input.id());
                    upsert.setString(3, input.kind());
                    upsert.setString(4, input.name());
                    if (input.parentId() == null) {
                        upsert.setNull(5, Types.VARCHAR);
                    } else {
                        upsert.setString(5, input.parentId());
                    }
                    if (input.httpMethod() == null) {
                        upsert.setNull(6, Types.VARCHAR);
                    } else {
                        upsert.setString(6, input.httpMethod());
                    }
                    if (input.path() == null) {
                        upsert.setNull(7, Types.VARCHAR);
                    } else {
                        upsert.setString(7, input.path());
                    }
                    upsert.setBoolean(8, input.candidate());
                    upsert.setLong(9, app.generation);
                    upsert.addBatch();
                }
                upsert.executeBatch();
            }
            long newVersion = app.version + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + t("app") + " SET version = ?, updated_at = ? WHERE app_id = ?")) {
                update.setLong(1, newVersion);
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, req.appId());
                update.executeUpdate();
            }
            try (PreparedStatement consume = connection.prepareStatement(
                    "UPDATE " + t("resource_preview") + " SET state = 'CONSUMED' WHERE preview_ref = ?")) {
                consume.setString(1, req.previewRef());
                consume.executeUpdate();
            }
            SyncResult result = new SyncResult("APPLY", "APPLIED", diff.added(), diff.removed(), diff.changed(),
                    List.of(), 0, newVersion, app.generation, diff.manifestDigest(), req.previewRef(), preview.expiresAt);
            if (!requestKey.isEmpty()) {
                insertReceipt(connection, requestKey, req.appId(), paramsDigest, result, now);
            }
            return result;
        });
    }

    /** 取消尚未消费的预览（延迟取消）：取消后 APPLY 拒绝。 */
    public SyncResult cancelPreview(String appId, String previewRef, Caller caller, Instant now) {
        requireManage(caller);
        return tx(connection -> {
            Row app = selectApp(connection, appId, false);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            requireTenant(caller, app.tenantId);
            PreviewRow preview = lockPreview(connection, previewRef);
            if (preview == null || !preview.appId.equals(appId)) {
                throw new CatalogException(ErrorCode.PREVIEW_NOT_FOUND, "preview not found");
            }
            if (!preview.subject.equals(caller.id())) {
                throw new CatalogException(ErrorCode.PREVIEW_SUBJECT_MISMATCH, "preview bound to another subject");
            }
            if ("CONSUMED".equals(preview.state)) {
                throw new CatalogException(ErrorCode.PREVIEW_ALREADY_USED, "preview already consumed");
            }
            if ("ISSUED".equals(preview.state)) {
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE " + t("resource_preview") + " SET state = 'CANCELLED' WHERE preview_ref = ?")) {
                    update.setString(1, previewRef);
                    update.executeUpdate();
                }
            }
            return new SyncResult("CANCEL", "CANCELLED", preview.added, preview.removed, preview.changed,
                    preview.blocked, preview.affectedGrants, app.version, app.generation, preview.manifestDigest,
                    previewRef, preview.expiresAt);
        });
    }

    // ---------- 资源读取与候选视图（API-021） ----------

    /**
     * 读取资源目录：接入管理可见全部；授权管理仅见候选功能类资源；跨租户调用隐藏（RESOURCES_HIDDEN）。
     * 返回当前目录版本与代次（首次授权可取当前代次）。
     */
    public ResourcesView listResources(String appId, String view, Caller caller) {
        if (caller == null || caller.actions() == null || caller.tenantId() == null) {
            throw new CatalogException(ErrorCode.UNAUTHORIZED, "caller required");
        }
        return tx(connection -> {
            Row app = selectApp(connection, appId, false);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            if (caller.tenantId().isEmpty() || !caller.tenantId().equals(app.tenantId)) {
                throw new CatalogException(ErrorCode.RESOURCES_HIDDEN, "resources hidden for tenant");
            }
            boolean manager = caller.actions().contains("catalog:manage");
            boolean viewer = caller.actions().contains("resource:view");
            String effectiveView = view == null ? "catalog" : view;
            if ("candidate".equals(effectiveView)) {
                if (!manager && !viewer) {
                    throw new CatalogException(ErrorCode.UNAUTHORIZED, "view not allowed");
                }
            } else if (!"catalog".equals(effectiveView) || !manager) {
                throw new CatalogException(ErrorCode.UNAUTHORIZED, "full catalog requires catalog:manage");
            }
            List<ResourceItem> items = new ArrayList<>();
            for (Application.ExistingResource resource : loadResources(connection, appId)) {
                if ("candidate".equals(effectiveView)
                        && (!"FUNCTION".equals(resource.kind()) || !resource.candidate())) {
                    continue;
                }
                items.add(new ResourceItem(resource.id(), resource.kind(), resource.name(), resource.parentId(),
                        resource.httpMethod(), resource.path(), resource.candidate()));
            }
            return new ResourcesView(List.copyOf(items), app.version, app.generation);
        });
    }

    // ---------- 授权候选绑定与代次 ----------

    /** 首次授权可取当前代次（expectedGeneration 为空时使用当前代次）；指定旧代次拒绝。 */
    public GrantBinding grantResource(String appId, String resourceId, String grantee, Long expectedGeneration,
                                      Caller caller, Instant now) {
        requireManage(caller);
        if (grantee == null || grantee.isBlank()) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "grantee required");
        }
        return tx(connection -> {
            Row app = selectApp(connection, appId, true);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            requireTenant(caller, app.tenantId);
            if (!app.enabled) {
                throw new CatalogException(ErrorCode.APP_DISABLED, "app disabled");
            }
            if (expectedGeneration != null && expectedGeneration != app.generation) {
                throw new CatalogException(ErrorCode.STALE_GENERATION, "grant bound to stale generation");
            }
            boolean exists = false;
            for (Application.ExistingResource resource : loadResources(connection, appId)) {
                if (resource.id().equals(resourceId)) {
                    exists = true;
                    break;
                }
            }
            if (!exists) {
                throw new CatalogException(ErrorCode.RESOURCE_NOT_FOUND, "resource not found");
            }
            String bindingId = "bnd_" + shortId();
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + t("resource_grant") + " (binding_id, app_id, resource_id, grantee, generation, "
                            + "created_at) VALUES (?, ?, ?, ?, ?, ?)")) {
                insert.setString(1, bindingId);
                insert.setString(2, appId);
                insert.setString(3, resourceId);
                insert.setString(4, grantee);
                insert.setLong(5, app.generation);
                insert.setTimestamp(6, Timestamp.from(now));
                insert.executeUpdate();
            }
            return new GrantBinding(bindingId, appId, resourceId, grantee, app.generation);
        });
    }

    /** 校验绑定是否仍有效：目录代次变化（关闭再恢复）或资源被移除后旧绑定无效。 */
    public BindingStatus validateBinding(String bindingId, Caller caller) {
        requireManage(caller);
        return tx(connection -> {
            GrantRow binding = null;
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT binding_id, app_id, resource_id, grantee, generation FROM " + t("resource_grant")
                            + " WHERE binding_id = ?")) {
                query.setString(1, bindingId);
                try (ResultSet rs = query.executeQuery()) {
                    if (rs.next()) {
                        binding = new GrantRow(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                                rs.getLong(5));
                    }
                }
            }
            if (binding == null) {
                throw new CatalogException(ErrorCode.NOT_FOUND, "binding not found");
            }
            Row app = selectApp(connection, binding.appId, false);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            requireTenant(caller, app.tenantId);
            if (!app.enabled) {
                return new BindingStatus(false, "APP_DISABLED", binding.generation, app.generation);
            }
            if (binding.generation != app.generation) {
                return new BindingStatus(false, "STALE_GENERATION", binding.generation, app.generation);
            }
            boolean exists = false;
            for (Application.ExistingResource resource : loadResources(connection, binding.appId)) {
                if (resource.id().equals(binding.resourceId)) {
                    exists = true;
                    break;
                }
            }
            if (!exists) {
                return new BindingStatus(false, "RESOURCE_REMOVED", binding.generation, app.generation);
            }
            return new BindingStatus(true, "VALID", binding.generation, app.generation);
        });
    }

    // ---------- 关闭/恢复与退出意图 ----------

    /**
     * 关闭产品并记录退出意图与影响：提升目录代次使旧绑定/预览失效；重复关闭幂等返回同一退出意图不重复提升代次。
     */
    public ExitImpact disableApp(String appId, long expectedVersion, Caller caller, Instant now) {
        requireManage(caller);
        return tx(connection -> {
            Row app = selectApp(connection, appId, true);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            requireTenant(caller, app.tenantId);
            if (!app.enabled) {
                ExitImpact existing = latestDisableIntent(connection, appId);
                if (existing != null) {
                    return existing;
                }
            }
            if (expectedVersion != app.version) {
                throw new CatalogException(ErrorCode.VERSION_CONFLICT, "app version conflict");
            }
            int clients = countWhere(connection, "client_policy", appId);
            int resources = countWhere(connection, "resource", appId);
            int grants = countWhere(connection, "resource_grant", appId);
            long newVersion = app.version + 1;
            long newGeneration = app.generation + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + t("app") + " SET enabled = false, version = ?, generation = ?, updated_at = ? "
                            + "WHERE app_id = ?")) {
                update.setLong(1, newVersion);
                update.setLong(2, newGeneration);
                update.setTimestamp(3, Timestamp.from(now));
                update.setString(4, appId);
                update.executeUpdate();
            }
            String intentId = "ext_" + shortId();
            insertExitIntent(connection, intentId, appId, "DISABLE", "COMPLETED", clients, resources, grants,
                    newGeneration, now);
            return new ExitImpact(intentId, appId, clients, resources, grants, newGeneration);
        });
    }

    /** 恢复产品：提升目录代次；重复恢复幂等不重复提升；旧代次绑定保持失效。 */
    public AppView enableApp(String appId, long expectedVersion, Caller caller, Instant now) {
        requireManage(caller);
        return tx(connection -> {
            Row app = selectApp(connection, appId, true);
            if (app == null) {
                throw new CatalogException(ErrorCode.APP_NOT_FOUND, "app not found");
            }
            requireTenant(caller, app.tenantId);
            if (app.enabled) {
                return viewOf(toDomainApp(connection, app));
            }
            if (expectedVersion != app.version) {
                throw new CatalogException(ErrorCode.VERSION_CONFLICT, "app version conflict");
            }
            long newVersion = app.version + 1;
            long newGeneration = app.generation + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + t("app") + " SET enabled = true, version = ?, generation = ?, updated_at = ? "
                            + "WHERE app_id = ?")) {
                update.setLong(1, newVersion);
                update.setLong(2, newGeneration);
                update.setTimestamp(3, Timestamp.from(now));
                update.setString(4, appId);
                update.executeUpdate();
            }
            insertExitIntent(connection, "ext_" + shortId(), appId, "ENABLE", "COMPLETED", 0, 0, 0, newGeneration, now);
            return viewOf(toDomainApp(connection, selectApp(connection, appId, false)));
        });
    }

    // ---------- 只读辅助 ----------

    public List<String> receipts(String appId) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT request_key || '|' || mode || '|' || status || '|' || version || '|' || added_ids || '|' "
                            + "|| removed_ids || '|' || changed_ids || '|' || blocked_ids || '|' || affected_grants || '|' "
                            + "|| manifest_digest || '|' || preview_ref FROM " + t("sync_receipt")
                            + " WHERE app_id = ? ORDER BY created_at, request_key")) {
                query.setString(1, appId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        rows.add(rs.getString(1));
                    }
                }
            }
            return rows;
        });
    }

    public List<String> exitIntents(String appId) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT intent_id || '|' || action || '|' || state || '|' || impact_clients || '|' "
                            + "|| impact_resources || '|' || impact_grants || '|' || generation FROM " + t("exit_intent")
                            + " WHERE app_id = ? ORDER BY created_at, intent_id")) {
                query.setString(1, appId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        rows.add(rs.getString(1));
                    }
                }
            }
            return rows;
        });
    }

    public int countRows(String tableName, String appId) {
        if (!TABLES.contains(tableName)) {
            throw new CatalogException(ErrorCode.INVALID_INPUT, "unknown table");
        }
        return tx(connection -> {
            if ("app".equals(tableName)) {
                try (PreparedStatement query = connection.prepareStatement(
                        "SELECT count(*) FROM " + t("app") + " WHERE app_id = ?")) {
                    query.setString(1, appId);
                    try (ResultSet rs = query.executeQuery()) {
                        rs.next();
                        return rs.getInt(1);
                    }
                }
            }
            return countWhere(connection, tableName, appId);
        });
    }

    // ---------- 内部实现 ----------

    private static final class Row {
        String appId;
        String name;
        String ownerId;
        String tenantId;
        List<String> pools;
        String mode;
        List<String> trustedEntries;
        boolean enabled;
        long version;
        long generation;
    }

    private record ReceiptRow(String appId, String paramsDigest, SyncResult result) {
    }

    private static final class PreviewRow {
        String previewRef;
        String appId;
        String subject;
        long expectedVersion;
        long generation;
        String manifestDigest;
        List<String> added;
        List<String> removed;
        List<String> changed;
        List<String> blocked;
        int affectedGrants;
        Instant insertedAt;
        Instant expiresAt;
        String state;
    }

    private record GrantRow(String bindingId, String appId, String resourceId, String grantee, long generation) {
    }

    /** 预览/应用共享的差异与删除影响评估结果。 */
    private record Plan(Application.Diff diff, List<String> blocked, int affectedGrants) {
    }

    /** 先解析方法路径映射与隐式删除（领域规则），再按授权绑定评估显式删除的影响。 */
    private Plan buildPlan(Connection connection, String appId, SyncRequest req) throws SQLException {
        List<Application.ExistingResource> existing = loadResources(connection, appId);
        Application.Diff diff;
        try {
            diff = Application.diff(existing, req.entries(), req.removed());
        } catch (Application.RuleException rule) {
            throw mapDomain(rule);
        }
        List<String> blocked = new ArrayList<>();
        int affectedGrants = 0;
        for (String removedId : diff.removed()) {
            int count = countGrants(connection, appId, removedId);
            if (count > 0) {
                blocked.add(removedId);
                affectedGrants += count;
            }
        }
        blocked.sort(String::compareTo);
        return new Plan(diff, List.copyOf(blocked), affectedGrants);
    }

    @FunctionalInterface
    private interface Work<T> {
        T apply(Connection connection) throws SQLException;
    }

    private void requireManage(Caller caller) {
        if (caller == null || caller.id() == null || caller.id().isBlank() || caller.actions() == null
                || !caller.actions().contains("catalog:manage")) {
            throw new CatalogException(ErrorCode.UNAUTHORIZED, "catalog:manage required");
        }
    }

    private void requireAnyManage(Caller caller) {
        requireManage(caller);
    }

    private void requireRead(Caller caller) {
        if (caller == null || caller.actions() == null
                || !(caller.actions().contains("catalog:manage") || caller.actions().contains("resource:view"))) {
            throw new CatalogException(ErrorCode.UNAUTHORIZED, "read action required");
        }
    }

    private void requireTenant(Caller caller, String tenantId) {
        if (caller.tenantId() == null || caller.tenantId().isEmpty() || !caller.tenantId().equals(tenantId)) {
            throw new CatalogException(ErrorCode.UNAUTHORIZED, "tenant mismatch");
        }
    }

    private CatalogException mapDomain(Application.RuleException rule) {
        ErrorCode code = switch (rule.code()) {
            case INVALID -> ErrorCode.INVALID_INPUT;
            case POOL_NOT_ALLOWED -> ErrorCode.POOL_NOT_ALLOWED;
            case CALLBACK_INVALID -> ErrorCode.CALLBACK_INVALID;
            case CALLBACK_CONFLICT -> ErrorCode.CALLBACK_CONFLICT;
            case GRANT_NOT_ALLOWED -> ErrorCode.GRANT_NOT_ALLOWED;
            case UNTRUSTED_ENTRY -> ErrorCode.UNTRUSTED_ENTRY;
            case UNKNOWN_FEATURE -> ErrorCode.UNKNOWN_FEATURE;
            case METHOD_MISMATCH -> ErrorCode.METHOD_MISMATCH;
            case UNBOUND_INTERFACE -> ErrorCode.UNBOUND_INTERFACE;
            case IMPLICIT_DELETE -> ErrorCode.IMPLICIT_DELETE;
            case BATCH_LIMIT -> ErrorCode.BATCH_LIMIT_EXCEEDED;
            case NOT_FOUND -> ErrorCode.NOT_FOUND;
        };
        return new CatalogException(code, rule.getMessage());
    }

    private Row selectApp(Connection connection, String appId, boolean lock) throws SQLException {
        String sql = "SELECT * FROM " + t("app") + " WHERE app_id = ?" + (lock ? " FOR UPDATE" : "");
        try (PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, appId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? mapRow(rs) : null;
            }
        }
    }

    private Row mapRow(ResultSet rs) throws SQLException {
        Row row = new Row();
        row.appId = rs.getString("app_id");
        row.name = rs.getString("name");
        row.ownerId = rs.getString("owner_id");
        row.tenantId = rs.getString("tenant_id");
        row.pools = split(rs.getString("pools"));
        row.mode = rs.getString("mode");
        row.trustedEntries = split(rs.getString("trusted_entries"));
        row.enabled = rs.getBoolean("enabled");
        row.version = rs.getLong("version");
        row.generation = rs.getLong("generation");
        return row;
    }

    private Application.App toDomainApp(Connection connection, Row app) throws SQLException {
        List<Application.ClientPolicy> clients = new ArrayList<>();
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + t("client_policy") + " WHERE app_id = ? ORDER BY env, entry_id")) {
            query.setString(1, app.appId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    clients.add(new Application.ClientPolicy(rs.getString("entry_id"), rs.getString("client_id"),
                            rs.getString("env"), rs.getString("kind"), app.appId, split(rs.getString("callbacks")),
                            split(rs.getString("logout_uris")), rs.getString("audience"),
                            split(rs.getString("scopes")), split(rs.getString("pool_ids")), split(rs.getString("grants"))));
                }
            }
        }
        return new Application.App(app.appId, app.name, app.ownerId, app.tenantId, app.pools, app.mode,
                new LinkedHashSet<>(app.trustedEntries), app.enabled, app.version, app.generation, clients);
    }

    private AppView viewOf(Application.App app) {
        return new AppView(app.appId(), app.name(), app.ownerId(), app.tenantId(), app.pools(), app.mode(),
                new ArrayList<>(app.trustedEntries()), app.enabled(), app.version(), app.generation(), app.clients());
    }

    private List<Application.ExistingResource> loadResources(Connection connection, String appId) throws SQLException {
        List<Application.ExistingResource> resources = new ArrayList<>();
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT resource_id, kind, name, parent_id, http_method, path, candidate FROM " + t("resource")
                        + " WHERE app_id = ? ORDER BY resource_id")) {
            query.setString(1, appId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    resources.add(new Application.ExistingResource(rs.getString(1), rs.getString(2), rs.getString(3),
                            rs.getString(4), rs.getString(5), rs.getString(6), rs.getBoolean(7)));
                }
            }
        }
        return resources;
    }

    private PreviewRow lockPreview(Connection connection, String previewRef) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + t("resource_preview") + " WHERE preview_ref = ? FOR UPDATE")) {
            query.setString(1, previewRef);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                PreviewRow row = new PreviewRow();
                row.previewRef = rs.getString("preview_ref");
                row.appId = rs.getString("app_id");
                row.subject = rs.getString("subject");
                row.expectedVersion = rs.getLong("expected_version");
                row.generation = rs.getLong("generation");
                row.manifestDigest = rs.getString("manifest_digest");
                row.added = split(rs.getString("added_ids"));
                row.removed = split(rs.getString("removed_ids"));
                row.changed = split(rs.getString("changed_ids"));
                row.blocked = split(rs.getString("blocked_ids"));
                row.affectedGrants = rs.getInt("affected_grants");
                row.insertedAt = rs.getTimestamp("inserted_at").toInstant();
                row.expiresAt = rs.getTimestamp("expires_at").toInstant();
                row.state = rs.getString("state");
                return row;
            }
        }
    }

    private ReceiptRow selectReceipt(Connection connection, String requestKey) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + t("sync_receipt") + " WHERE request_key = ?")) {
            query.setString(1, requestKey);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                Timestamp expires = rs.getTimestamp("expires_at");
                SyncResult result = new SyncResult(rs.getString("mode"), rs.getString("status"),
                        split(rs.getString("added_ids")), split(rs.getString("removed_ids")),
                        split(rs.getString("changed_ids")), split(rs.getString("blocked_ids")),
                        rs.getInt("affected_grants"), rs.getLong("version"), rs.getLong("generation"),
                        rs.getString("manifest_digest"), rs.getString("preview_ref"),
                        expires == null ? null : expires.toInstant());
                return new ReceiptRow(rs.getString("app_id"), rs.getString("params_digest"), result);
            }
        }
    }

    private void insertReceipt(Connection connection, String requestKey, String appId, String paramsDigest,
                               SyncResult result, Instant now) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + t("sync_receipt") + " (request_key, app_id, params_digest, mode, status, version, "
                        + "generation, added_ids, removed_ids, changed_ids, blocked_ids, affected_grants, manifest_digest, "
                        + "preview_ref, expires_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, requestKey);
            insert.setString(2, appId);
            insert.setString(3, paramsDigest);
            insert.setString(4, result.mode());
            insert.setString(5, result.status());
            insert.setLong(6, result.version());
            insert.setLong(7, result.generation());
            insert.setString(8, join(result.added()));
            insert.setString(9, join(result.removed()));
            insert.setString(10, join(result.changed()));
            insert.setString(11, join(result.blocked()));
            insert.setInt(12, result.affectedGrants());
            insert.setString(13, result.manifestDigest());
            insert.setString(14, result.previewRef() == null ? "" : result.previewRef());
            if (result.expiresAt() == null) {
                insert.setNull(15, Types.TIMESTAMP_WITH_TIMEZONE);
            } else {
                insert.setTimestamp(15, Timestamp.from(result.expiresAt()));
            }
            insert.setTimestamp(16, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private void insertExitIntent(Connection connection, String intentId, String appId, String action, String state,
                                  int clients, int resources, int grants, long generation, Instant now)
            throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + t("exit_intent") + " (intent_id, app_id, action, state, impact_clients, "
                        + "impact_resources, impact_grants, generation, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, intentId);
            insert.setString(2, appId);
            insert.setString(3, action);
            insert.setString(4, state);
            insert.setInt(5, clients);
            insert.setInt(6, resources);
            insert.setInt(7, grants);
            insert.setLong(8, generation);
            insert.setTimestamp(9, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private ExitImpact latestDisableIntent(Connection connection, String appId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT intent_id, impact_clients, impact_resources, impact_grants, generation FROM " + t("exit_intent")
                        + " WHERE app_id = ? AND action = 'DISABLE' ORDER BY created_at DESC, intent_id DESC LIMIT 1")) {
            query.setString(1, appId);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                return new ExitImpact(rs.getString(1), appId, rs.getInt(2), rs.getInt(3), rs.getInt(4), rs.getLong(5));
            }
        }
    }

    private int countGrants(Connection connection, String appId, String resourceId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT count(*) FROM " + t("resource_grant") + " WHERE app_id = ? AND resource_id = ?")) {
            query.setString(1, appId);
            query.setString(2, resourceId);
            try (ResultSet rs = query.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        }
    }

    private int countWhere(Connection connection, String tableName, String appId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT count(*) FROM " + t(tableName) + " WHERE app_id = ?")) {
            query.setString(1, appId);
            try (ResultSet rs = query.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        }
    }

    private String paramsDigest(SyncRequest req) {
        StringBuilder canonical = new StringBuilder();
        canonical.append(req.appId()).append('|').append(req.mode()).append('|').append(req.expectedVersion())
                .append('|').append(req.manifestDigest() == null ? "-" : req.manifestDigest()).append('|')
                .append(req.previewRef() == null ? "-" : req.previewRef()).append('\n');
        List<String> lines = new ArrayList<>();
        if (req.entries() != null) {
            for (Application.ResourceInput input : req.entries()) {
                lines.add(Application.canonicalInput(input));
            }
        }
        lines.sort(String::compareTo);
        for (String line : lines) {
            canonical.append(line).append('\n');
        }
        List<String> removed = new ArrayList<>(req.removed() == null ? List.of() : req.removed());
        removed.sort(String::compareTo);
        for (String id : removed) {
            canonical.append("removed:").append(id).append('\n');
        }
        return sha256Hex(canonical.toString());
    }

    private static List<String> split(String text) {
        if (text == null || text.isEmpty()) {
            return List.of();
        }
        return List.of(text.split(","));
    }

    private static String join(List<String> values) {
        return String.join(",", values);
    }

    private static String shortId() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 12);
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException("sha256 unavailable", error);
        }
    }

    private String t(String name) {
        return "\"" + schema + "\"." + name;
    }

    private Connection open() throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(jdbcUrl, props);
    }

    private <T> T tx(Work<T> work) {
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            T result = work.apply(connection);
            connection.commit();
            return result;
        } catch (CatalogException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("catalog tx failed", error);
        } finally {
            closeQuietly(connection);
        }
    }

    private static void rollbackQuietly(Connection connection) {
        if (connection != null) {
            try {
                connection.rollback();
            } catch (SQLException ignored) {
                // 回滚失败不掩盖主异常
            }
        }
    }

    private static void closeQuietly(Connection connection) {
        if (connection != null) {
            try {
                connection.close();
            } catch (SQLException ignored) {
                // 关闭失败不影响结果
            }
        }
    }
}
