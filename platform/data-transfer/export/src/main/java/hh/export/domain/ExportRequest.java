package hh.export.domain;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Predicate;

/**
 * S08 受控异步导出（BC-008）：注册式数据源与字段白名单、创建/执行/下载三次授权、
 * 提交范围与当前范围取交集、字段策略版本快照、下载前整件重验与清理失效旧制品；
 * 支持稳定复合键分批游标、主体/筛选/范围绑定及全链路审计。
 */
public final class ExportRequest {
    public static final class ExportException extends RuntimeException {
        private final String reason;
        public ExportException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Row(String id, String department, String updatedAt, Map<String, String> values) {
        public Row {
            values = Collections.unmodifiableMap(new LinkedHashMap<>(values));
        }
    }

    public record AuditEvent(String action, String tenantId, String subjectId, String jobId, String detail) {}
    public record ScopeSnapshot(Set<String> departments, List<String> fields) {}
    public record ExecutionResult(String jobId, String status, String refId, int rowCount, List<String> fields, int policyVersion) {}
    public record DownloadDecision(boolean allowed, String reason, String jobId, String refId) {}
    public record Page(List<Map<String, String>> rows, String nextCursor, boolean done, int total) {}

    private static final class Grant {
        final Set<String> permissions = new LinkedHashSet<>();
        final Set<String> departments = new LinkedHashSet<>();
    }

    private static final class SourceDef {
        String name;
        final LinkedHashSet<String> fields = new LinkedHashSet<>();
        final List<Row> rows = new ArrayList<>();
        final Map<String, Predicate<Row>> filters = new LinkedHashMap<>();
        final Map<String, Boolean> maskedFields = new LinkedHashMap<>();
        int policyVersion = 1;
    }

    private static final class Job {
        String id;
        String tenantId;
        String subjectId;
        String appId;
        String purpose;
        String sourceName;
        List<String> fields = new ArrayList<>();
        String filterRef;
        ScopeSnapshot initialScope;
        String status = "CREATED";
        String refId;
        List<Row> snapshotRows;
        String snapshotFingerprint;
    }

    private static final class Artifact {
        String refId;
        String jobId;
        String tenantId;
        String subjectId;
        String content;
        List<String> fields = new ArrayList<>();
        Set<String> rowIds = new LinkedHashSet<>();
        Set<String> departments = new LinkedHashSet<>();
        int policyVersion;
        boolean revoked;
    }

    private final Map<String, SourceDef> sources = new LinkedHashMap<>();
    private final Map<String, Grant> grants = new LinkedHashMap<>();
    private final Map<String, Job> jobs = new LinkedHashMap<>();
    private final Map<String, Artifact> artifacts = new LinkedHashMap<>();
    private final List<AuditEvent> audit = new ArrayList<>();
    private long seq = 0;

    /** 注册租户数据源与字段白名单；数据行与筛选入口均来自服务端注册表。 */
    public synchronized void registerSource(String tenantId, String source, List<String> fields, List<Row> rows) {
        validateTenant(tenantId);
        validateName(source, "INVALID_SOURCE");
        if (fields == null || fields.isEmpty() || rows == null) throw new ExportException("INVALID_INPUT");
        SourceDef def = new SourceDef();
        def.name = source;
        for (String field : fields) {
            if (field == null || !field.matches("[A-Za-z][A-Za-z0-9_]*")) throw new ExportException("INVALID_FIELD");
            if (!def.fields.add(field)) throw new ExportException("INVALID_FIELD");
            def.maskedFields.put(field, false);
        }
        for (Row row : rows) {
            if (row == null || row.id() == null || row.department() == null || row.updatedAt() == null) {
                throw new ExportException("INVALID_INPUT");
            }
            def.rows.add(row);
        }
        sources.put(key(tenantId, source), def);
    }

    /** 注册服务端筛选引用；客户端只能提交引用名，不能拼接 SQL 或列名。 */
    public synchronized void registerFilter(String tenantId, String source, String filterRef, Predicate<Row> predicate) {
        SourceDef def = source(tenantId, source);
        validateName(filterRef, "INVALID_FILTER");
        if (predicate == null) throw new ExportException("INVALID_INPUT");
        def.filters.put(filterRef, predicate);
    }

    /** 授权/更新主体权限与部门范围（导出范围只能在此基础上收窄）。 */
    public synchronized void grant(String tenantId, String subjectId, String permission, Set<String> departments) {
        validateTenant(tenantId);
        validateName(subjectId, "INVALID_INPUT");
        if (blank(permission) || !permission.matches("[A-Za-z0-9_.-]{1,80}")) throw new ExportException("INVALID_INPUT");
        Grant grant = grants.computeIfAbsent(key(tenantId, subjectId), ignored -> new Grant());
        grant.permissions.add(permission);
        if (departments != null) {
            grant.departments.clear();
            for (String dept : departments) if (dept != null && !dept.isBlank()) grant.departments.add(dept);
        }
    }

    public synchronized void revoke(String tenantId, String subjectId, String permission) {
        Grant grant = grants.get(key(tenantId, subjectId));
        if (grant != null) grant.permissions.remove(permission);
    }

    public synchronized void setDepartments(String tenantId, String subjectId, Set<String> departments) {
        Grant grant = grants.computeIfAbsent(key(tenantId, subjectId), ignored -> new Grant());
        grant.departments.clear();
        if (departments != null) for (String dept : departments) if (dept != null && !dept.isBlank()) grant.departments.add(dept);
    }

    /** 调整字段导出策略（明文/脱敏）并推进字段策略版本；旧制品在重验时自动失效。 */
    public synchronized int setFieldMasked(String tenantId, String source, String field, boolean masked) {
        SourceDef def = source(tenantId, source);
        if (!def.fields.contains(field)) throw new ExportException("FIELD_NOT_ALLOWED");
        if (def.maskedFields.get(field) != masked) {
            def.maskedFields.put(field, masked);
            def.policyVersion++;
        }
        return def.policyVersion;
    }

    /** 模拟源记录转移：更新部门并推进来源版本，用于验证旧制品整件重验。 */
    public synchronized void moveRow(String tenantId, String source, String rowId, String newDepartment) {
        SourceDef def = source(tenantId, source);
        for (int i = 0; i < def.rows.size(); i++) {
            Row row = def.rows.get(i);
            if (row.id().equals(rowId)) {
                Map<String, String> values = new LinkedHashMap<>(row.values());
                def.rows.set(i, new Row(row.id(), newDepartment, row.updatedAt(), values));
                def.policyVersion++;
                return;
            }
        }
        throw new ExportException("ROW_NOT_FOUND");
    }

    /** 创建导出申请：校验注册源、字段白名单、筛选引用与服务端提交范围，不读取数据。 */
    public synchronized String create(String tenantId, String subjectId, String appId, String purpose,
                                      String source, List<String> fields, String filterRef) {
        validateTenant(tenantId);
        if (blank(subjectId) || blank(appId) || blank(purpose) || blank(source) || fields == null || fields.isEmpty()) {
            throw new ExportException("INVALID_INPUT");
        }
        SourceDef def = source(tenantId, source);
        validateName(filterRef, "INVALID_FILTER");
        if (!def.filters.containsKey(filterRef)) {
            audit("export.create.denied", tenantId, subjectId, "", "UNKNOWN_FILTER");
            throw new ExportException("UNKNOWN_FILTER");
        }
        LinkedHashSet<String> requested = new LinkedHashSet<>();
        for (String field : fields) {
            if (field == null || !field.matches("[A-Za-z][A-Za-z0-9_]*")) {
                audit("export.create.denied", tenantId, subjectId, "", "INVALID_FIELD");
                throw new ExportException("INVALID_FIELD");
            }
            if (!def.fields.contains(field) || !requested.add(field)) {
                audit("export.create.denied", tenantId, subjectId, "", "FIELD_NOT_ALLOWED");
                throw new ExportException("FIELD_NOT_ALLOWED");
            }
        }
        Grant grant = requireGrant(tenantId, subjectId, "export.create", "UNAUTHORIZED_CREATE");
        if (grant.departments.isEmpty()) {
            audit("export.create.denied", tenantId, subjectId, "", "NO_SCOPE");
            throw new ExportException("NO_SCOPE");
        }
        Job job = new Job();
        job.id = "export-" + (++seq);
        job.tenantId = tenantId;
        job.subjectId = subjectId;
        job.appId = appId;
        job.purpose = purpose;
        job.sourceName = source;
        job.fields.addAll(requested);
        job.filterRef = filterRef;
        job.initialScope = new ScopeSnapshot(Set.copyOf(grant.departments), List.copyOf(requested));
        jobs.put(key(tenantId, job.id), job);
        audit("export.create.success", tenantId, subjectId, job.id, "source=" + source + ",fields=" + String.join(",", requested));
        return job.id;
    }

    /** 执行导出：重新校验 export.execute 权限，取提交范围与当前权限交集，生成临时制品与审计。 */
    public synchronized ExecutionResult execute(String tenantId, String subjectId, String jobId) {
        validateTenant(tenantId);
        Job job = job(tenantId, jobId);
        if (!Objects.equals(job.subjectId, subjectId)) throw new ExportException("FORBIDDEN");
        Grant grant = requireGrant(tenantId, subjectId, "export.execute", "UNAUTHORIZED_EXECUTE");
        SourceDef def = source(tenantId, job.sourceName);
        Set<String> effectiveDepts = intersect(job.initialScope.departments(), grant.departments);
        List<Row> rows = collectRows(def, job, effectiveDepts);
        String content = render(def, job.fields, rows);
        Artifact artifact = new Artifact();
        artifact.refId = "artifact-" + (++seq);
        artifact.jobId = job.id;
        artifact.tenantId = tenantId;
        artifact.subjectId = subjectId;
        artifact.content = content;
        artifact.fields.addAll(job.fields);
        Set<String> rowIds = new LinkedHashSet<>();
        Set<String> departments = new LinkedHashSet<>();
        for (Row row : rows) {
            rowIds.add(row.id());
            departments.add(row.department());
        }
        artifact.rowIds.addAll(rowIds);
        artifact.departments.addAll(departments);
        artifact.policyVersion = def.policyVersion;
        artifacts.put(artifact.refId, artifact);
        job.status = "COMPLETED";
        job.refId = artifact.refId;
        audit("export.execute.success", tenantId, subjectId, job.id,
                "ref=" + artifact.refId + ",rows=" + rows.size() + ",policyVersion=" + artifact.policyVersion);
        return new ExecutionResult(job.id, job.status, artifact.refId, rows.size(), List.copyOf(job.fields), artifact.policyVersion);
    }

    /** 下载前整件重验：字段策略变化、范围收窄或记录转移时废止旧制品，任何越权行都不交付。 */
    public synchronized DownloadDecision revalidate(String tenantId, String subjectId, String jobId) {
        Job job = jobs.get(key(tenantId, jobId));
        if (job == null) return new DownloadDecision(false, "NOT_FOUND", jobId, null);
        if (!Objects.equals(job.subjectId, subjectId)) return new DownloadDecision(false, "FORBIDDEN", jobId, job.refId);
        Grant grant = grants.get(key(tenantId, subjectId));
        if (grant == null || !grant.permissions.contains("export.download")) {
            audit("export.download.denied", tenantId, subjectId, jobId, "UNAUTHORIZED_DOWNLOAD");
            return new DownloadDecision(false, "UNAUTHORIZED_DOWNLOAD", jobId, job.refId);
        }
        Artifact artifact = job.refId == null ? null : artifacts.get(job.refId);
        if (artifact == null) return new DownloadDecision(false, "NOT_READY", jobId, null);
        if (artifact.revoked) return new DownloadDecision(false, "ARTIFACT_REVOKED", jobId, artifact.refId);
        SourceDef def = source(tenantId, job.sourceName);
        if (def.policyVersion != artifact.policyVersion) {
            artifact.revoked = true;
            job.status = "STALE";
            audit("export.revalidate.stale", tenantId, subjectId, jobId, "POLICY_CHANGED");
            return new DownloadDecision(false, "POLICY_CHANGED", jobId, artifact.refId);
        }
        Set<String> currentDepts = intersect(job.initialScope.departments(), grant.departments);
        List<Row> visible = collectRows(def, job, currentDepts);
        Set<String> visibleIds = new LinkedHashSet<>();
        for (Row row : visible) visibleIds.add(row.id());
        for (String rowId : artifact.rowIds) {
            if (!visibleIds.contains(rowId)) {
                artifact.revoked = true;
                job.status = "STALE";
                audit("export.revalidate.stale", tenantId, subjectId, jobId, "SCOPE_NARROWED");
                return new DownloadDecision(false, "SCOPE_NARROWED", jobId, artifact.refId);
            }
        }
        return new DownloadDecision(true, "ALLOWED", job.id, artifact.refId);
    }

    /** 下载整个制品：必须通过当前权限与范围整件重验；旧 ref_id 直链同样重验。 */
    public synchronized String download(String tenantId, String subjectId, String jobId) {
        DownloadDecision decision = revalidate(tenantId, subjectId, jobId);
        if (!decision.allowed()) {
            audit("export.download.denied", tenantId, subjectId, jobId, decision.reason());
            throw new ExportException(decision.reason());
        }
        Artifact artifact = artifacts.get(decision.refId());
        audit("export.download.success", tenantId, subjectId, jobId, "ref=" + artifact.refId);
        return artifact.content;
    }

    public synchronized String downloadByRef(String tenantId, String subjectId, String refId) {
        Artifact artifact = artifacts.get(refId);
        if (artifact == null || !Objects.equals(artifact.tenantId, tenantId)) throw new ExportException("NOT_FOUND");
        return download(tenantId, subjectId, artifact.jobId);
    }

    /** 稳定复合键分批读取；游标绑定主体、筛选引用、范围指纹与字段策略版本，变化即拒绝。 */
    public synchronized Page executePage(String tenantId, String subjectId, String jobId, String filterRef,
                                         String cursor, int limit) {
        if (limit <= 0 || limit > 100) throw new ExportException("INVALID_INPUT");
        Job job = job(tenantId, jobId);
        if (!Objects.equals(job.subjectId, subjectId)) throw new ExportException("FORBIDDEN");
        if (!Objects.equals(job.filterRef, filterRef)) {
            audit("export.cursor.denied", tenantId, subjectId, jobId, "CURSOR_FILTER_MISMATCH");
            throw new ExportException("CURSOR_FILTER_MISMATCH");
        }
        Grant grant = requireGrant(tenantId, subjectId, "export.execute", "UNAUTHORIZED_EXECUTE");
        SourceDef def = source(tenantId, job.sourceName);
        Set<String> effectiveDepts = intersect(job.initialScope.departments(), grant.departments);
        String fingerprint = fingerprint(effectiveDepts, def.policyVersion);
        if (blank(cursor)) {
            job.snapshotRows = collectRows(def, job, effectiveDepts);
            job.snapshotFingerprint = fingerprint;
        } else if (job.snapshotRows == null || !fingerprint.equals(job.snapshotFingerprint)) {
            audit("export.cursor.denied", tenantId, subjectId, jobId, "CURSOR_SCOPE_CHANGED");
            throw new ExportException("CURSOR_SCOPE_CHANGED");
        }
        int offset = 0;
        if (!blank(cursor)) {
            String raw;
            try {
                raw = new String(Base64.getUrlDecoder().decode(cursor), StandardCharsets.UTF_8);
            } catch (IllegalArgumentException error) {
                throw new ExportException("INVALID_CURSOR");
            }
            String[] parts = raw.split("\\n", -1);
            if (parts.length != 5) throw new ExportException("INVALID_CURSOR");
            if (!job.id.equals(parts[0])) throw new ExportException("INVALID_CURSOR");
            if (!subjectId.equals(parts[1])) {
                audit("export.cursor.denied", tenantId, subjectId, jobId, "CURSOR_SUBJECT_MISMATCH");
                throw new ExportException("CURSOR_SUBJECT_MISMATCH");
            }
            if (!filterRef.equals(parts[2])) throw new ExportException("CURSOR_FILTER_MISMATCH");
            if (!fingerprint.equals(parts[3])) {
                audit("export.cursor.denied", tenantId, subjectId, jobId, "CURSOR_SCOPE_CHANGED");
                throw new ExportException("CURSOR_SCOPE_CHANGED");
            }
            try {
                offset = Integer.parseInt(parts[4]);
            } catch (NumberFormatException error) {
                throw new ExportException("INVALID_CURSOR");
            }
            if (offset < 0 || offset > job.snapshotRows.size()) throw new ExportException("INVALID_CURSOR");
        }
        List<Map<String, String>> page = new ArrayList<>();
        int end = Math.min(job.snapshotRows.size(), offset + limit);
        for (int i = offset; i < end; i++) {
            Row row = job.snapshotRows.get(i);
            Map<String, String> values = new LinkedHashMap<>();
            values.put("id", row.id());
            values.put("department", row.department());
            for (String field : job.fields) {
                String value = row.values().getOrDefault(field, "");
                values.put(field, Boolean.TRUE.equals(def.maskedFields.get(field)) ? mask(value) : value);
            }
            page.add(values);
        }
        String next = end < job.snapshotRows.size()
                ? Base64.getUrlEncoder().withoutPadding().encodeToString(
                        (job.id + "\n" + subjectId + "\n" + filterRef + "\n" + fingerprint + "\n" + end)
                                .getBytes(StandardCharsets.UTF_8))
                : null;
        audit("export.page", tenantId, subjectId, jobId, "offset=" + offset + ",count=" + page.size());
        return new Page(page, next, next == null, job.snapshotRows.size());
    }

    public synchronized List<AuditEvent> auditEvents(String tenantId) {
        List<AuditEvent> result = new ArrayList<>();
        for (AuditEvent event : audit) if (tenantId.equals(event.tenantId())) result.add(event);
        return result;
    }

    private List<Row> collectRows(SourceDef def, Job job, Set<String> depts) {
        Predicate<Row> filter = def.filters.getOrDefault(job.filterRef, row -> true);
        List<Row> rows = new ArrayList<>();
        for (Row row : def.rows) {
            if (depts.contains(row.department()) && filter.test(row)) rows.add(row);
        }
        rows.sort(Comparator.comparing(Row::updatedAt).thenComparing(Row::id));
        return rows;
    }

    private static String render(SourceDef def, List<String> fields, List<Row> rows) {
        StringBuilder out = new StringBuilder();
        out.append("id,department");
        for (String field : fields) out.append(',').append(field);
        out.append('\n');
        for (Row row : rows) {
            out.append(csv(row.id())).append(',').append(csv(row.department()));
            for (String field : fields) {
                String value = row.values().getOrDefault(field, "");
                if (Boolean.TRUE.equals(def.maskedFields.get(field))) value = mask(value);
                out.append(',').append(csv(value));
            }
            out.append('\n');
        }
        return out.toString();
    }

    private static String csv(String value) {
        if (value == null) return "";
        if (value.contains(",") || value.contains("\"") || value.contains("\n")) {
            return "\"" + value.replace("\"", "\"\"") + "\"";
        }
        return value;
    }

    private static String mask(String value) {
        if (value == null || value.isEmpty()) return "";
        if (value.length() >= 7) return value.substring(0, 3) + "****" + value.substring(value.length() - 4);
        return "***";
    }

    private Grant requireGrant(String tenantId, String subjectId, String permission, String reason) {
        Grant grant = grants.get(key(tenantId, subjectId));
        if (grant == null || !grant.permissions.contains(permission)) {
            audit("export.authorize.denied", tenantId, subjectId, "", reason);
            throw new ExportException(reason);
        }
        return grant;
    }

    private Job job(String tenantId, String jobId) {
        Job job = jobs.get(key(tenantId, jobId));
        if (job == null) throw new ExportException("NOT_FOUND");
        return job;
    }

    private SourceDef source(String tenantId, String source) {
        SourceDef def = sources.get(key(tenantId, source));
        if (def == null) throw new ExportException("UNKNOWN_SOURCE");
        return def;
    }

    private void audit(String action, String tenantId, String subjectId, String jobId, String detail) {
        audit.add(new AuditEvent(action, tenantId, subjectId, jobId, detail));
    }

    private static Set<String> intersect(Set<String> a, Set<String> b) {
        Set<String> result = new LinkedHashSet<>(a);
        result.retainAll(b);
        return result;
    }

    private static String fingerprint(Set<String> departments, int policyVersion) {
        List<String> sorted = new ArrayList<>(departments);
        Collections.sort(sorted);
        return String.join(",", sorted) + "#" + policyVersion;
    }

    private static void validateTenant(String tenantId) {
        if (blank(tenantId)) throw new ExportException("INVALID_INPUT");
    }

    private static void validateName(String value, String reason) {
        if (blank(value) || !value.matches("[A-Za-z0-9_-]{1,80}")) throw new ExportException(reason);
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }

    private static String key(String tenantId, String name) {
        return tenantId + "|" + name;
    }
}
