package hh.query.interfaces;

import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * BC-015 版本中心只读查询模块（API-076 / API-077 / API-078）。
 *
 * <p>本模块只消费公开 DTO 与合成样本，不复制领域聚合、不做发布/审批/策略修改/豁免/回滚等写入判断。
 * 只读身份独立鉴权：必须持有 {@code versions.read} 权限，且只能读取授权 app 范围内的数据；
 * 任何拒绝都在构造响应正文之前抛出，不返回正文数据，也不产生登记增量。
 */
public final class VersionQuery {

    /** 只读查询权限标识。 */
    public static final String PERMISSION_READ = "versions.read";

    /** 拒绝原因码：与契约失败矩阵对应，不携带正文数据。 */
    public enum Reason {
        /** 身份缺失或未持有 versions.read。 */
        UNAUTHORIZED,
        /** 已鉴权但目标 app 不在授权范围。 */
        FORBIDDEN,
        /** 必填参数缺失或非法。 */
        INVALID_INPUT,
        /** 授权范围内不存在的应用/环境。 */
        NOT_FOUND
    }

    /** 查询拒绝异常：拒绝时不向调用方返回任何版本正文数据。 */
    public static final class RejectedException extends RuntimeException {
        private final Reason reason;

        public RejectedException(Reason reason, String message) {
            super(message);
            this.reason = reason;
        }

        public Reason reason() {
            return reason;
        }
    }

    /** 只读身份：权限集合与授权 app 范围在构造时固化为不可变副本。 */
    public record Principal(String subject, Set<String> permissions, Set<String> appScope) {
        public Principal {
            Objects.requireNonNull(permissions, "permissions");
            Objects.requireNonNull(appScope, "appScope");
            permissions = Set.copyOf(permissions);
            appScope = Set.copyOf(appScope);
        }
    }

    // ---------- 样本 DTO（不可变记录；声明与观测分离，混合不关单，未知不放行） ----------

    /** 清单行（API-076 Target / API-077 targets 条目）。 */
    public record VersionRow(String appId, String env, String baseline, String ownerId,
                             List<String> capabilities, String revisionId, String status,
                             boolean declared, String note) {
        public VersionRow {
            capabilities = List.copyOf(capabilities);
        }
    }

    /** 构建记录（API-077 builds 条目）。 */
    public record BuildRow(String digest, String revisionId, List<Map<String, String>> resolved,
                           String evidenceRef, String builtAt) {
        public BuildRow {
            resolved = List.copyOf(resolved);
        }
    }

    /** 在线批次回执（API-077 batches 条目）；缺回执时 receiptMissing 为 true，不得判为成功。 */
    public record BatchRow(String appId, String env, String batch, String digest, String configVer,
                           String migration, double traffic, boolean healthy, String observedAt,
                           String evidenceRef, boolean mixed, boolean receiptMissing, boolean rolledBack) {
    }

    /** 升级跟踪条目（API-078 items 条目）；appId/env 为内部归属，不进入响应正文。 */
    public record UpgradeRow(String upgradeId, String appId, String env, String status, String decision,
                             String ruleId, String ownerId, String reason, String target, List<String> affected,
                             Instant deadline, String evidenceRef) {
        public UpgradeRow {
            affected = List.copyOf(affected);
        }
    }

    /** 详情视图：目标声明、构建记录、在线批次与置信度。 */
    public record DetailView(List<VersionRow> targets, List<BuildRow> builds, List<BatchRow> batches,
                             String confidence) {
        public DetailView {
            targets = List.copyOf(targets);
            builds = List.copyOf(builds);
            batches = List.copyOf(batches);
        }
    }

    private static final Instant CLOCK = Instant.parse("2027-01-01T00:00:00Z");
    private static final String DIGEST_A = "a".repeat(64);
    private static final String DIGEST_B = "b".repeat(64);
    private static final String DIGEST_C = "c".repeat(64);
    private static final String DIGEST_D = "d".repeat(64);

    private final Instant now;
    private final List<VersionRow> versions;
    private final Map<String, DetailView> details;
    private final List<UpgradeRow> upgrades;
    /** 成功读取登记计数；拒绝路径不增量，供只读反例核对零增量。 */
    private int servedRecords;

    public VersionQuery(Instant now) {
        this.now = now == null ? CLOCK : now;
        this.versions = buildVersions();
        this.details = buildDetails();
        this.upgrades = buildUpgrades();
    }

    /** 固定合成样本：A 的 test/prod 可对比（prod 为旧实例/回退，受影响能力 messages.bulk），B/test 待核实，B/prod 声明缺失。 */
    private static List<VersionRow> buildVersions() {
        List<VersionRow> rows = new ArrayList<>();
        rows.add(new VersionRow("A", "test", "1.0.0", "team1", List.of("messages.bulk"), "rev1",
                "MIXED", true, null));
        rows.add(new VersionRow("A", "prod", "1.0.0", "team1", List.of("messages.bulk"), "rev1",
                "ROLLED_BACK", true, "旧实例/回退，受影响能力 messages.bulk"));
        rows.add(new VersionRow("B", "test", "1.1.0", "team2", List.of("orders.batch"), "rev2",
                "UNVERIFIED", true, null));
        rows.add(new VersionRow("B", "prod", null, "team2", List.of(), "rev2",
                "UNVERIFIED", false, "声明缺失，待补齐目标基线"));
        return List.copyOf(rows);
    }

    private static Map<String, DetailView> buildDetails() {
        Map<String, DetailView> map = new LinkedHashMap<>();
        // A/test：混合批次不关单，置信度 MIXED；第二批次缺回执且不健康。
        List<VersionRow> aTestTargets = List.of(new VersionRow("A", "test", "1.0.0", "team1",
                List.of("messages.bulk"), "rev1", "MIXED", true, null));
        List<BuildRow> aTestBuilds = List.of(new BuildRow(DIGEST_A, "rev1",
                List.of(resolved("name", "on"), resolved("source", "pipeline")),
                "sample1", "2027-01-01T00:00:00Z"));
        List<BatchRow> aTestBatches = List.of(
                new BatchRow("A", "test", "batch1", DIGEST_A, "cfg1", "V1", 1.0, true,
                        "2027-01-01T00:00:00Z", "sample1", false, false, false),
                new BatchRow("A", "test", "batch2", DIGEST_B, "cfg2", "V2", 0.5, false,
                        "2027-01-01T00:00:00Z", null, true, true, false));
        map.put("A|test", new DetailView(aTestTargets, aTestBuilds, aTestBatches, "MIXED"));

        // A/prod：旧实例回退批次，置信度 ROLLED_BACK。
        List<VersionRow> aProdTargets = List.of(new VersionRow("A", "prod", "1.0.0", "team1",
                List.of("messages.bulk"), "rev1", "ROLLED_BACK", true, "旧实例/回退"));
        List<BuildRow> aProdBuilds = List.of(new BuildRow(DIGEST_C, "rev1",
                List.of(resolved("name", "on")), "sample2", "2026-12-30T00:00:00Z"));
        List<BatchRow> aProdBatches = List.of(
                new BatchRow("A", "prod", "batch-rb", DIGEST_C, "cfg1", "V1", 1.0, true,
                        "2026-12-31T00:00:00Z", "receipt-rb", false, false, true));
        map.put("A|prod", new DetailView(aProdTargets, aProdBuilds, aProdBatches, "ROLLED_BACK"));

        // B/test：批次缺回执，待核实，置信度 UNVERIFIED，不得出现 VERIFIED/成功状态。
        List<VersionRow> bTestTargets = List.of(new VersionRow("B", "test", "1.1.0", "team2",
                List.of("orders.batch"), "rev2", "UNVERIFIED", true, null));
        List<BuildRow> bTestBuilds = List.of(new BuildRow(DIGEST_D, "rev2",
                List.of(resolved("name", "on")), "sample3", "2027-01-01T00:00:00Z"));
        List<BatchRow> bTestBatches = List.of(
                new BatchRow("B", "test", "batch-u", DIGEST_D, "cfg3", "V1", 0.2, true,
                        "2027-01-01T00:00:00Z", null, false, true, false));
        map.put("B|test", new DetailView(bTestTargets, bTestBuilds, bTestBatches, "UNVERIFIED"));

        // B/prod：声明缺失，无构建记录与在线批次，置信度 UNVERIFIED。
        List<VersionRow> bProdTargets = List.of(new VersionRow("B", "prod", null, "team2",
                List.of(), "rev2", "UNVERIFIED", false, "声明缺失"));
        map.put("B|prod", new DetailView(bProdTargets, List.of(), List.of(), "UNVERIFIED"));
        return Map.copyOf(map);
    }

    private static List<UpgradeRow> buildUpgrades() {
        List<UpgradeRow> rows = new ArrayList<>();
        rows.add(new UpgradeRow("up-1", "A", "test", "BLOCKED", "BLOCK", "rule1", "team1",
                "旧版批量能力已到强制期限", "2.0.0", List.of("messages.bulk"),
                Instant.parse("2027-01-02T00:00:00Z"), "proof1"));
        rows.add(new UpgradeRow("up-2", "A", "prod", "ROLLED_BACK", "DENY", "rule2", "team1",
                "回退保留待观察，不得关闭任务", "2.0.0", List.of("messages.bulk"),
                Instant.parse("2026-12-31T00:00:00Z"), "proof2"));
        rows.add(new UpgradeRow("up-3", "B", "test", "PENDING", "PENDING", "rule3", "team2",
                "灰度批次观察中，不关单", "1.2.0", List.of("orders.batch"),
                Instant.parse("2027-01-10T00:00:00Z"), null));
        rows.add(new UpgradeRow("up-4", "B", "prod", "BLOCKED", "BLOCK", "rule4", "team2",
                "缺有效策略声明，阻塞升级", "1.2.0", List.of(),
                Instant.parse("2026-12-30T00:00:00Z"), "proof4"));
        return List.copyOf(rows);
    }

    // ---------- 鉴权 ----------

    private void requireRead(Principal principal) {
        if (principal == null || !principal.permissions().contains(PERMISSION_READ)) {
            throw new RejectedException(Reason.UNAUTHORIZED, "missing " + PERMISSION_READ);
        }
    }

    private void requireScope(Principal principal, String appId) {
        if (!principal.appScope().contains(appId)) {
            throw new RejectedException(Reason.FORBIDDEN, "application out of scope: " + appId);
        }
    }

    private static void requireText(String value, Reason reason, String message) {
        if (value == null || value.isBlank()) {
            throw new RejectedException(reason, message);
        }
    }

    // ---------- API-076 GET /v1/versions ----------

    /**
     * 接入清单查询：按 app_id/env/owner_id/capability/status 筛选，按授权范围过滤并分页。
     * 返回 {@code items / unknown / total / request_id}；unknown 为声明缺失条目数。
     */
    public Map<String, Object> listVersions(Principal principal, String appId, String env, String ownerId,
                                             String capability, String status, Integer page, Integer size) {
        requireRead(principal);
        List<VersionRow> filtered = new ArrayList<>();
        for (VersionRow row : versions) {
            if (!principal.appScope().contains(row.appId())) {
                continue;
            }
            if (appId != null && !appId.isBlank() && !appId.equals(row.appId())) {
                continue;
            }
            if (env != null && !env.isBlank() && !env.equals(row.env())) {
                continue;
            }
            if (ownerId != null && !ownerId.isBlank() && !ownerId.equals(row.ownerId())) {
                continue;
            }
            if (capability != null && !capability.isBlank() && !row.capabilities().contains(capability)) {
                continue;
            }
            if (status != null && !status.isBlank() && !status.equals(row.status())) {
                continue;
            }
            filtered.add(row);
        }
        int unknown = 0;
        for (VersionRow row : filtered) {
            if (!row.declared()) {
                unknown++;
            }
        }
        List<Map<String, Object>> items = paginate(filtered, page, size).stream()
                .map(VersionQuery::versionRowJson)
                .toList();
        synchronized (this) {
            servedRecords += items.size();
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("items", items);
        body.put("unknown", unknown);
        body.put("total", filtered.size());
        body.put("request_id", "req-076");
        return body;
    }

    // ---------- API-077 GET /v1/versions/detail ----------

    /**
     * 三方核对详情：app_id/env 必填。返回 {@code targets / builds / batches / confidence / request_id}。
     * 缺回执批次标记待核实；混合批次不关单；置信度不得为 VERIFIED/成功。
     */
    public Map<String, Object> detail(Principal principal, String appId, String env) {
        requireRead(principal);
        requireText(appId, Reason.INVALID_INPUT, "app_id required");
        requireText(env, Reason.INVALID_INPUT, "env required");
        requireScope(principal, appId);
        String key = appId + "|" + env;
        DetailView view = details.get(key);
        if (view == null) {
            throw new RejectedException(Reason.NOT_FOUND, "detail not found: " + key);
        }
        synchronized (this) {
            servedRecords += view.targets().size() + view.builds().size() + view.batches().size();
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("targets", view.targets().stream().map(VersionQuery::versionRowJson).toList());
        body.put("builds", view.builds().stream().map(VersionQuery::buildRowJson).toList());
        body.put("batches", view.batches().stream().map(VersionQuery::batchRowJson).toList());
        body.put("confidence", view.confidence());
        body.put("request_id", "req-077");
        return body;
    }

    // ---------- API-078 GET /v1/versions/upgrades ----------

    /**
     * 升级跟踪查询：按 app_id/env/status/overdue 筛选，overdue 按服务端可控时钟判断。
     * 灰度批次不关闭（pending 保留）；回退/阻塞状态原样保留。返回 {@code items / pending / total / request_id}。
     */
    public Map<String, Object> upgrades(Principal principal, String appId, String env, String status,
                                        Boolean overdue, Integer page, Integer size) {
        requireRead(principal);
        requireText(appId, Reason.INVALID_INPUT, "app_id required");
        requireText(env, Reason.INVALID_INPUT, "env required");
        requireScope(principal, appId);
        List<UpgradeRow> filtered = new ArrayList<>();
        for (UpgradeRow row : upgrades) {
            if (!appId.equals(row.appId()) || !env.equals(row.env())) {
                continue;
            }
            if (status != null && !status.isBlank() && !status.equals(row.status())) {
                continue;
            }
            boolean isOverdue = row.deadline() != null && now.isAfter(row.deadline());
            if (overdue != null && overdue != isOverdue) {
                continue;
            }
            filtered.add(row);
        }
        int pending = 0;
        for (UpgradeRow row : filtered) {
            if ("PENDING".equals(row.status())) {
                pending++;
            }
        }
        List<Map<String, Object>> items = paginate(filtered, page, size).stream()
                .map(row -> upgradeRowJson(row, isOverdue(row)))
                .toList();
        synchronized (this) {
            servedRecords += items.size();
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("items", items);
        body.put("pending", pending);
        body.put("total", filtered.size());
        body.put("request_id", "req-078");
        return body;
    }

    private boolean isOverdue(UpgradeRow row) {
        return row.deadline() != null && now.isAfter(row.deadline());
    }

    // ---------- 分页与响应组装 ----------

    private static <T> List<T> paginate(List<T> source, Integer page, Integer size) {
        int pageNo = page == null || page < 1 ? 1 : page;
        int pageSize = size == null || size < 1 ? 20 : size;
        int from = Math.min((pageNo - 1) * pageSize, source.size());
        int to = Math.min(from + pageSize, source.size());
        return List.copyOf(source.subList(from, to));
    }

    private static Map<String, Object> versionRowJson(VersionRow row) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("app_id", row.appId());
        map.put("env", row.env());
        map.put("baseline", row.baseline());
        map.put("owner_id", row.ownerId());
        map.put("capabilities", row.capabilities());
        map.put("revision_id", row.revisionId());
        map.put("status", row.status());
        map.put("declared", row.declared());
        if (row.note() != null) {
            map.put("note", row.note());
        }
        return map;
    }

    private static Map<String, Object> buildRowJson(BuildRow row) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("digest", row.digest());
        map.put("revision_id", row.revisionId());
        map.put("resolved", row.resolved());
        map.put("evidence_ref", row.evidenceRef());
        map.put("built_at", row.builtAt());
        return map;
    }

    private static Map<String, Object> batchRowJson(BatchRow row) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("app_id", row.appId());
        map.put("env", row.env());
        map.put("batch", row.batch());
        map.put("digest", row.digest());
        map.put("config_ver", row.configVer());
        map.put("migration", row.migration());
        map.put("traffic", row.traffic());
        map.put("healthy", row.healthy());
        map.put("observed_at", row.observedAt());
        map.put("evidence_ref", row.evidenceRef());
        map.put("mixed", row.mixed());
        map.put("receipt_missing", row.receiptMissing());
        map.put("rolled_back", row.rolledBack());
        return map;
    }

    private Map<String, Object> upgradeRowJson(UpgradeRow row, boolean overdue) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("upgrade_id", row.upgradeId());
        map.put("status", row.status());
        map.put("decision", row.decision());
        map.put("rule_id", row.ruleId());
        map.put("owner_id", row.ownerId());
        map.put("reason", row.reason());
        map.put("target", row.target());
        map.put("affected", row.affected());
        map.put("deadline", row.deadline() == null ? null : row.deadline().toString());
        map.put("evidence_ref", row.evidenceRef());
        map.put("overdue", overdue);
        return map;
    }

    /** 成功读取登记计数（拒绝路径不增量），供只读反例核对零增量。 */
    public synchronized int servedRecords() {
        return servedRecords;
    }

    // ---------- main：输出三份脱敏合成查询响应 JSON ----------

    /** 检查器入口：不依赖第三方 JSON 库，手工确定性序列化三份响应。 */
    public static void main(String[] args) {
        System.out.flush();
        System.setOut(new PrintStream(System.out, true, StandardCharsets.UTF_8));
        VersionQuery query = new VersionQuery(CLOCK);
        Principal principal = new Principal("reader", Set.of(PERMISSION_READ), Set.of("A", "B"));

        Map<String, Object> api076 = query.listVersions(principal, null, null, null, null, null, null, null);
        Map<String, Object> api077 = query.detail(principal, "A", "test");
        Map<String, Object> api078 = query.upgrades(principal, "B", "test", null, null, null, null);

        System.out.println("=== API-076 GET /v1/versions ===");
        System.out.println(toJson(api076));
        System.out.println("=== API-077 GET /v1/versions/detail?app_id=A&env=test ===");
        System.out.println(toJson(api077));
        System.out.println("=== API-078 GET /v1/versions/upgrades?app_id=B&env=test ===");
        System.out.println(toJson(api078));
    }

    private static Map<String, String> resolved(String key, String value) {
        Map<String, String> map = new LinkedHashMap<>();
        map.put("key", key);
        map.put("value", value);
        return map;
    }

    /** 确定性 JSON 序列化：Map 按插入顺序，字符串转义控制字符与引号。 */
    static String toJson(Object value) {
        StringBuilder out = new StringBuilder();
        appendJson(out, value);
        return out.toString();
    }

    @SuppressWarnings("unchecked")
    private static void appendJson(StringBuilder out, Object value) {
        if (value == null) {
            out.append("null");
        } else if (value instanceof Map<?, ?> map) {
            out.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                appendJson(out, String.valueOf(entry.getKey()));
                out.append(':');
                appendJson(out, entry.getValue());
            }
            out.append('}');
        } else if (value instanceof List<?> list) {
            out.append('[');
            boolean first = true;
            for (Object item : list) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                appendJson(out, item);
            }
            out.append(']');
        } else if (value instanceof String text) {
            appendString(out, text);
        } else if (value instanceof Boolean bool) {
            out.append(bool);
        } else if (value instanceof Number number) {
            out.append(number);
        } else {
            appendString(out, String.valueOf(value));
        }
    }

    private static void appendString(StringBuilder out, String text) {
        out.append('"');
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            switch (c) {
                case '"' -> out.append("\\\"");
                case '\\' -> out.append("\\\\");
                case '\n' -> out.append("\\n");
                case '\r' -> out.append("\\r");
                case '\t' -> out.append("\\t");
                default -> {
                    if (c < 0x20) {
                        out.append(String.format("\\u%04x", (int) c));
                    } else {
                        out.append(c);
                    }
                }
            }
        }
        out.append('"');
    }
}
