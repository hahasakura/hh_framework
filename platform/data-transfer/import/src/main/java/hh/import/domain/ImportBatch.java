package hh.imports.domain;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * S09 批量导入与错误回执（BC-008）：版本化 CSV 模板、试校验行级错误回执、
 * 确认导入整批原子提交与批次重放幂等；预检到提交之间角色/字段权限/租户状态变化时重验整批，
 * 跨租户引用、敏感列越权、过期模板与批中失败均保持零写。
 */
public final class ImportBatch {
    public static final class ImportException extends RuntimeException {
        private final String reason;
        public ImportException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record TemplateView(int version, List<String> columns, Set<String> sensitiveColumns, boolean expired) {}
    public record RowError(int row, int column, String columnName, String code, String message) {}
    public record ValidationResult(String batchId, int errorsCount, String errorRef, int version, String status, String digest) {}
    public record BatchReceipt(String batchId, String jobId, String status, int recordCount, int version) {}
    public record AuditEvent(String action, String tenantId, String subjectId, String batchId, String detail) {}

    @FunctionalInterface
    public interface BatchWriter {
        void commitAll(List<Map<String, String>> rows);
    }

    private static final class TemplateDef {
        String source;
        int version;
        List<String> columns = new ArrayList<>();
        Set<String> sensitive = new LinkedHashSet<>();
        boolean expired;
    }

    private static final class FileDef {
        String tenantId;
        String ref;
        String content;
    }

    private static final class SubjectState {
        final Set<String> permissions = new LinkedHashSet<>();
        long roleVersion = 1;
    }

    private static final class Batch {
        String id;
        String tenantId;
        String subjectId;
        String source;
        int templateVersion;
        String fileRef;
        String digest;
        String status;
        String errorRef;
        String jobId;
        int version = 1;
        long roleVersion;
        List<Map<String, String>> rows = new ArrayList<>();
    }

    private static final class Receipt {
        String errorRef;
        String tenantId;
        String subjectId;
        String batchId;
        List<RowError> errors = new ArrayList<>();
    }

    private final Map<String, TemplateDef> templates = new LinkedHashMap<>();
    private final Map<String, Integer> latestTemplate = new LinkedHashMap<>();
    private final Map<String, FileDef> files = new LinkedHashMap<>();
    private final Map<String, String> fileOwners = new LinkedHashMap<>();
    private final Map<String, SubjectState> subjects = new LinkedHashMap<>();
    private final Map<String, Boolean> suspended = new LinkedHashMap<>();
    private final Map<String, Batch> batches = new LinkedHashMap<>();
    private final Map<String, Receipt> receipts = new LinkedHashMap<>();
    private final List<Map<String, String>> committed = new ArrayList<>();
    private final List<AuditEvent> audit = new ArrayList<>();
    private long seq = 0;

    /** 注册版本化 CSV 模板并标记敏感列（敏感列需要 import.sensitive 权限）。 */
    public synchronized TemplateView registerTemplate(String tenantId, String source, int version,
                                                      List<String> columns, Set<String> sensitiveColumns) {
        validateTenant(tenantId);
        validateName(source, "INVALID_INPUT");
        if (version <= 0 || columns == null || columns.isEmpty()) throw new ImportException("INVALID_INPUT");
        LinkedHashSet<String> cols = new LinkedHashSet<>();
        for (String column : columns) {
            if (column == null || !column.matches("[A-Za-z][A-Za-z0-9_]*") || !cols.add(column)) {
                throw new ImportException("INVALID_TEMPLATE");
            }
        }
        String key = templateKey(tenantId, source, version);
        if (templates.containsKey(key)) throw new ImportException("TEMPLATE_VERSION_EXISTS");
        TemplateDef def = new TemplateDef();
        def.source = source;
        def.version = version;
        def.columns.addAll(cols);
        if (sensitiveColumns != null) {
            for (String column : sensitiveColumns) {
                if (!cols.contains(column)) throw new ImportException("INVALID_TEMPLATE");
                def.sensitive.add(column);
            }
        }
        templates.put(key, def);
        int current = latestTemplate.getOrDefault(tenantKey(tenantId, source), 0);
        latestTemplate.put(tenantKey(tenantId, source), Math.max(current, version));
        return view(def);
    }

    public synchronized TemplateView template(String tenantId, String source) {
        Integer version = latestTemplate.get(tenantKey(tenantId, source));
        if (version == null) throw new ImportException("UNKNOWN_TEMPLATE");
        return view(templates.get(templateKey(tenantId, source, version)));
    }

    public synchronized void expireTemplate(String tenantId, String source, int version) {
        TemplateDef def = templates.get(templateKey(tenantId, source, version));
        if (def == null) throw new ImportException("UNKNOWN_TEMPLATE");
        def.expired = true;
    }

    /** 登记租户文件引用；同一 ref 跨租户复用会被识别为 CROSS_TENANT。 */
    public synchronized void putFile(String tenantId, String fileRef, String csv) {
        validateTenant(tenantId);
        validateName(fileRef, "INVALID_INPUT");
        if (csv == null) throw new ImportException("INVALID_INPUT");
        String owner = fileOwners.get(fileRef);
        if (owner != null && !owner.equals(tenantId)) throw new ImportException("CROSS_TENANT");
        FileDef file = new FileDef();
        file.tenantId = tenantId;
        file.ref = fileRef;
        file.content = csv;
        files.put(key(tenantId, fileRef), file);
        fileOwners.put(fileRef, tenantId);
    }

    /** 设置主体权限并推进角色版本；预检后任何角色/字段授权变化都会使旧批次确认失败。 */
    public synchronized void setPermissions(String tenantId, String subjectId, Set<String> permissions) {
        validateTenant(tenantId);
        validateName(subjectId, "INVALID_INPUT");
        SubjectState state = subjects.computeIfAbsent(key(tenantId, subjectId), ignored -> new SubjectState());
        Set<String> next = new LinkedHashSet<>();
        if (permissions != null) for (String p : permissions) if (p != null && !p.isBlank()) next.add(p);
        if (!state.permissions.equals(next)) {
            state.permissions.clear();
            state.permissions.addAll(next);
            state.roleVersion++;
        }
    }

    public synchronized void setTenantSuspended(String tenantId, boolean value) {
        validateTenant(tenantId);
        suspended.put(tenantId, value);
    }

    /** 试校验：只生成批次与行级错误回执，不写业务数据；无错批次状态为 VALIDATED。 */
    public synchronized ValidationResult validate(String tenantId, String subjectId, String fileRef,
                                                 int templateVersion, String source) {
        validateTenant(tenantId);
        validateName(subjectId, "INVALID_INPUT");
        validateName(fileRef, "INVALID_INPUT");
        validateName(source, "INVALID_INPUT");
        requirePermission(tenantId, subjectId, "import.validate", "UNAUTHORIZED_VALIDATE");
        TemplateDef def = templates.get(templateKey(tenantId, source, templateVersion));
        if (def == null) throw new ImportException("UNKNOWN_TEMPLATE");
        if (def.expired) {
            audit("import.validate.denied", tenantId, subjectId, "", "TEMPLATE_EXPIRED");
            throw new ImportException("TEMPLATE_EXPIRED");
        }
        String owner = fileOwners.get(fileRef);
        if (owner == null) throw new ImportException("FILE_NOT_FOUND");
        if (!owner.equals(tenantId)) {
            audit("import.validate.denied", tenantId, subjectId, "", "CROSS_TENANT");
            throw new ImportException("CROSS_TENANT");
        }
        FileDef file = files.get(key(tenantId, fileRef));
        if (file == null) throw new ImportException("FILE_NOT_FOUND");
        SubjectState state = subject(tenantId, subjectId);
        if (!def.sensitive.isEmpty() && !state.permissions.contains("import.sensitive")) {
            audit("import.validate.denied", tenantId, subjectId, "", "SENSITIVE_COLUMN_FORBIDDEN");
            throw new ImportException("SENSITIVE_COLUMN_FORBIDDEN");
        }

        List<RowError> rowErrors = new ArrayList<>();
        List<Map<String, String>> validRows = new ArrayList<>();
        String[] lines = splitLines(file.content);
        if (lines.length == 0) throw new ImportException("INVALID_HEADER");
        List<String> header = parseLine(lines[0]);
        List<String> expected = def.columns;
        boolean headerMatches = header.size() == expected.size();
        if (headerMatches) {
            for (int i = 0; i < expected.size(); i++) {
                if (!expected.get(i).equals(header.get(i).trim())) headerMatches = false;
            }
        }
        if (!headerMatches) throw new ImportException("INVALID_HEADER");
        LinkedHashSet<String> seenKeys = new LinkedHashSet<>();
        for (int lineIndex = 1; lineIndex < lines.length; lineIndex++) {
            int rowNumber = lineIndex + 1;
            List<String> values = parseLine(lines[lineIndex]);
            if (values.size() != expected.size()) {
                rowErrors.add(new RowError(rowNumber, expected.size(), "", "COLUMN_COUNT",
                        "列数应为 " + expected.size() + "，实际为 " + values.size()));
                continue;
            }
            boolean rowFailed = false;
            for (int col = 0; col < expected.size(); col++) {
                String column = expected.get(col);
                String value = values.get(col).trim();
                if (value.isEmpty()) {
                    rowErrors.add(new RowError(rowNumber, col + 1, column, "REQUIRED_MISSING", "必填列为空"));
                    rowFailed = true;
                } else if ("email".equals(column) && !value.matches("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$")) {
                    rowErrors.add(new RowError(rowNumber, col + 1, column, "INVALID_EMAIL", "邮箱格式非法"));
                    rowFailed = true;
                }
            }
            String keyValue = values.get(0).trim();
            if (!keyValue.isEmpty() && !seenKeys.add(keyValue)) {
                rowErrors.add(new RowError(rowNumber, 1, expected.get(0), "DUPLICATE_KEY", "批次内主键重复"));
                rowFailed = true;
            }
            if (!rowFailed) {
                Map<String, String> row = new LinkedHashMap<>();
                for (int col = 0; col < expected.size(); col++) row.put(expected.get(col), values.get(col).trim());
                validRows.add(row);
            }
        }

        Batch batch = new Batch();
        batch.id = "batch-" + (++seq);
        batch.tenantId = tenantId;
        batch.subjectId = subjectId;
        batch.source = source;
        batch.templateVersion = templateVersion;
        batch.fileRef = fileRef;
        batch.digest = digest(file.content);
        batch.roleVersion = state.roleVersion;
        batch.status = rowErrors.isEmpty() ? "VALIDATED" : "INVALID";
        if (rowErrors.isEmpty()) {
            batch.rows.addAll(validRows);
        } else {
            batch.errorRef = "error-" + (++seq);
            Receipt receipt = new Receipt();
            receipt.errorRef = batch.errorRef;
            receipt.tenantId = tenantId;
            receipt.subjectId = subjectId;
            receipt.batchId = batch.id;
            receipt.errors.addAll(rowErrors);
            receipts.put(key(tenantId, receipt.errorRef), receipt);
        }
        batches.put(key(tenantId, batch.id), batch);
        audit("import.validate.success", tenantId, subjectId, batch.id,
                "status=" + batch.status + ",errors=" + rowErrors.size());
        return new ValidationResult(batch.id, rowErrors.size(), batch.errorRef, batch.version, batch.status, batch.digest);
    }

    public synchronized List<RowError> readReceipt(String tenantId, String subjectId, String errorRef) {
        validateTenant(tenantId);
        validateName(subjectId, "INVALID_INPUT");
        validateName(errorRef, "INVALID_INPUT");
        requirePermission(tenantId, subjectId, "import.receipt.read", "UNAUTHORIZED_RECEIPT");
        Receipt receipt = receipts.get(key(tenantId, errorRef));
        if (receipt == null) throw new ImportException("RECEIPT_NOT_FOUND");
        return List.copyOf(receipt.errors);
    }

    public synchronized BatchReceipt confirm(String tenantId, String subjectId, String batchId,
                                             String digest, int expectedVersion) {
        return confirmWithWriter(tenantId, subjectId, batchId, digest, expectedVersion, null);
    }

    /** 确认导入：提交前重验摘要、版本、角色版本、租户状态、模板与文件；默认整批原子写入。 */
    public synchronized BatchReceipt confirmWithWriter(String tenantId, String subjectId, String batchId,
                                                       String digest, int expectedVersion, BatchWriter writer) {
        validateTenant(tenantId);
        Batch batch = batches.get(key(tenantId, batchId));
        if (batch == null) throw new ImportException("NOT_FOUND");
        if (!Objects.equals(batch.subjectId, subjectId)) throw new ImportException("FORBIDDEN");
        requirePermission(tenantId, subjectId, "import.confirm", "UNAUTHORIZED_CONFIRM");
        if (!Objects.equals(batch.digest, digest)) {
            audit("import.confirm.denied", tenantId, subjectId, batchId, "DIGEST_MISMATCH");
            throw new ImportException("DIGEST_MISMATCH");
        }
        if (expectedVersion != batch.version) {
            audit("import.confirm.denied", tenantId, subjectId, batchId, "VERSION_CONFLICT");
            throw new ImportException("VERSION_CONFLICT");
        }
        if ("COMMITTED".equals(batch.status)) {
            audit("import.confirm.replay", tenantId, subjectId, batchId, "job=" + batch.jobId);
            return new BatchReceipt(batch.id, batch.jobId, batch.status, batch.rows.size(), batch.version);
        }
        if ("INVALID".equals(batch.status)) {
            audit("import.confirm.denied", tenantId, subjectId, batchId, "BATCH_INVALID");
            throw new ImportException("BATCH_INVALID");
        }
        if (Boolean.TRUE.equals(suspended.get(tenantId))) {
            audit("import.confirm.denied", tenantId, subjectId, batchId, "TENANT_SUSPENDED");
            throw new ImportException("TENANT_SUSPENDED");
        }
        SubjectState state = subject(tenantId, subjectId);
        if (state.roleVersion != batch.roleVersion) {
            audit("import.confirm.denied", tenantId, subjectId, batchId, "PERMISSION_CHANGED");
            throw new ImportException("PERMISSION_CHANGED");
        }
        TemplateDef def = templates.get(templateKey(tenantId, batch.source, batch.templateVersion));
        if (def == null) throw new ImportException("UNKNOWN_TEMPLATE");
        if (def.expired) throw new ImportException("TEMPLATE_EXPIRED");
        if (!def.sensitive.isEmpty() && !state.permissions.contains("import.sensitive")) {
            throw new ImportException("SENSITIVE_COLUMN_FORBIDDEN");
        }
        FileDef file = files.get(key(tenantId, batch.fileRef));
        if (file == null || !digest(file.content).equals(batch.digest)) {
            audit("import.confirm.denied", tenantId, subjectId, batchId, "DATA_CHANGED");
            throw new ImportException("DATA_CHANGED");
        }

        List<Map<String, String>> snapshot = new ArrayList<>();
        for (Map<String, String> row : batch.rows) snapshot.add(Collections.unmodifiableMap(new LinkedHashMap<>(row)));
        try {
            if (writer == null) {
                // 内存默认端口一次性提交全部行，异常前不改变已提交集合
                committed.addAll(snapshot);
            } else {
                writer.commitAll(Collections.unmodifiableList(snapshot));
            }
        } catch (RuntimeException error) {
            audit("import.confirm.denied", tenantId, subjectId, batchId, "COMMIT_FAILED");
            throw new ImportException("COMMIT_FAILED");
        }
        batch.status = "COMMITTED";
        batch.jobId = "import-job-" + (++seq);
        audit("import.confirm.success", tenantId, subjectId, batch.id, "job=" + batch.jobId + ",rows=" + snapshot.size());
        return new BatchReceipt(batch.id, batch.jobId, batch.status, snapshot.size(), batch.version);
    }

    public synchronized List<Map<String, String>> committedRecords(String tenantId) {
        List<Map<String, String>> copy = new ArrayList<>();
        for (Map<String, String> row : committed) copy.add(new LinkedHashMap<>(row));
        return copy;
    }

    public synchronized List<AuditEvent> auditEvents(String tenantId) {
        List<AuditEvent> result = new ArrayList<>();
        for (AuditEvent event : audit) if (tenantId.equals(event.tenantId())) result.add(event);
        return result;
    }

    public static String digest(String csv) {
        try {
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(csv.getBytes(StandardCharsets.UTF_8));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(hash);
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private TemplateView view(TemplateDef def) {
        return new TemplateView(def.version, List.copyOf(def.columns), Set.copyOf(def.sensitive), def.expired);
    }

    private void requirePermission(String tenantId, String subjectId, String permission, String reason) {
        SubjectState state = subjects.get(key(tenantId, subjectId));
        if (state == null || !state.permissions.contains(permission)) {
            audit("import.authorize.denied", tenantId, subjectId, "", reason);
            throw new ImportException(reason);
        }
    }

    private SubjectState subject(String tenantId, String subjectId) {
        SubjectState state = subjects.get(key(tenantId, subjectId));
        if (state == null) throw new ImportException("UNAUTHORIZED_VALIDATE");
        return state;
    }

    private void audit(String action, String tenantId, String subjectId, String batchId, String detail) {
        audit.add(new AuditEvent(action, tenantId, subjectId, batchId, detail));
    }

    private static String[] splitLines(String csv) {
        String normalized = csv.startsWith("\ufeff") ? csv.substring(1) : csv;
        normalized = normalized.replace("\r\n", "\n").replace('\r', '\n');
        List<String> lines = new ArrayList<>();
        for (String line : normalized.split("\n", -1)) {
            if (line.trim().isEmpty() && lines.size() > 0) continue;
            lines.add(line);
        }
        while (!lines.isEmpty() && lines.get(lines.size() - 1).trim().isEmpty()) lines.remove(lines.size() - 1);
        return lines.toArray(new String[0]);
    }

    /** 最小 CSV 解析：支持双引号包裹、转义双引号与逗号；不执行任何公式或客户端 SQL。 */
    private static List<String> parseLine(String line) {
        List<String> values = new ArrayList<>();
        StringBuilder current = new StringBuilder();
        boolean quoted = false;
        for (int i = 0; i < line.length(); i++) {
            char ch = line.charAt(i);
            if (ch == '"') {
                if (quoted && i + 1 < line.length() && line.charAt(i + 1) == '"') {
                    current.append('"');
                    i++;
                } else {
                    quoted = !quoted;
                }
            } else if (ch == ',' && !quoted) {
                values.add(current.toString());
                current.setLength(0);
            } else {
                current.append(ch);
            }
        }
        values.add(current.toString());
        return values;
    }

    private static void validateTenant(String tenantId) {
        if (tenantId == null || tenantId.isBlank()) throw new ImportException("INVALID_INPUT");
    }

    private static void validateName(String value, String reason) {
        if (value == null || value.isBlank() || !value.matches("[A-Za-z0-9_-]{1,80}")) {
            throw new ImportException(reason);
        }
    }

    private static String key(String tenantId, String name) {
        return tenantId + "|" + name;
    }

    private static String tenantKey(String tenantId, String source) {
        return tenantId + "|" + source;
    }

    private static String templateKey(String tenantId, String source, int version) {
        return tenantId + "|" + source + "|" + version;
    }
}
