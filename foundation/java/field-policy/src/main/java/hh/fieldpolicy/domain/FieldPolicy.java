package hh.fieldpolicy.domain;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * P08 字段策略与写入检查（BC-004）：同一敏感字段可按行（本人明文/非本人脱敏）应用不同授权来源；
 * 字段裁剪在返回浏览器之前完成，保留命中的策略来源；禁止借排序、筛选、聚合、导出探测受限值；
 * 写入拒绝额外管理字段、越权修改负责人与未授权字段。
 */
public final class FieldPolicy {
    public static final class FieldPolicyException extends RuntimeException {
        private final String reason;

        public FieldPolicyException(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public enum Scope { SELF, ALL }

    public record Rule(String policyId, String subjectId, String resourceId, String action, String field,
                       Scope scope, boolean plaintext, boolean mask) {
    }

    public record Row(long id, String owner, Map<String, String> values) {
    }

    public record FieldResult(String value, String mode, List<String> sources) {
    }

    public record RenderedRow(long id, String owner, Map<String, String> fields, Map<String, List<String>> sources) {
    }

    public record RenderedResult(List<RenderedRow> rows) {
    }

    private static final Set<String> MANAGEMENT_FIELDS = Set.of("tenantId", "admin", "role", "permissions", "system", "status");

    private final List<Rule> rules = new ArrayList<>();
    private final Set<String> writable = new LinkedHashSet<>();

    public synchronized void addRule(Rule rule) {
        if (rule == null || rule.policyId() == null || rule.subjectId() == null || rule.resourceId() == null
                || rule.action() == null || rule.field() == null || rule.scope() == null) {
            throw new FieldPolicyException("INVALID_INPUT");
        }
        rules.add(rule);
    }

    public synchronized void allowWrite(String resourceId, String action, String field) {
        writable.add(resourceId + "|" + action + "|" + field);
    }

    /** 解析单行单字段：仅命中规则按来源合并（本人明文优先，其次脱敏，否则拒绝且不返回原文）。 */
    public synchronized FieldResult evaluate(String subject, String resourceId, String action, Row row, String field) {
        List<String> plainSources = new ArrayList<>();
        List<String> maskSources = new ArrayList<>();
        for (Rule rule : rules) {
            if (!rule.subjectId().equals(subject) || !rule.resourceId().equals(resourceId)
                    || !rule.action().equals(action) || !rule.field().equals(field)) {
                continue;
            }
            boolean own = Objects.equals(row.owner(), subject);
            if (rule.scope() == Scope.ALL || (rule.scope() == Scope.SELF && own)) {
                if (rule.plaintext()) {
                    plainSources.add(rule.policyId());
                } else if (rule.mask()) {
                    maskSources.add(rule.policyId());
                }
            }
        }
        if (!plainSources.isEmpty()) {
            return new FieldResult(row.values().get(field), "plaintext", List.copyOf(plainSources));
        }
        if (!maskSources.isEmpty()) {
            // 脱敏发生在返回浏览器之前，原文不离开服务端
            return new FieldResult("***", "masked", List.copyOf(maskSources));
        }
        return new FieldResult(null, "denied", List.of());
    }

    /** 渲染返回给浏览器的行：裁剪/脱敏在服务端完成；排序/筛选/聚合/导出探测受限字段一律拒绝。 */
    public synchronized RenderedResult render(String subject, String resourceId, String action, List<Row> rows,
                                              List<String> fields, String sortBy, Map<String, String> filters,
                                              String aggregateField, List<String> exportFields) {
        if (rows == null) {
            throw new FieldPolicyException("INVALID_INPUT");
        }
        if (sortBy != null && !sortBy.isBlank() && isRestricted(subject, resourceId, action, rows, sortBy)) {
            throw new FieldPolicyException("SENSITIVE_SORT_DENIED");
        }
        if (filters != null) {
            for (String field : filters.keySet()) {
                if (isRestricted(subject, resourceId, action, rows, field)) {
                    throw new FieldPolicyException("SENSITIVE_FILTER_DENIED");
                }
            }
        }
        if (aggregateField != null && !aggregateField.isBlank()
                && isRestricted(subject, resourceId, action, rows, aggregateField)) {
            throw new FieldPolicyException("SENSITIVE_AGGREGATE_DENIED");
        }
        if (exportFields != null && !exportFields.isEmpty()) {
            if (exportFields.stream().anyMatch(f -> isRestricted(subject, resourceId, action, rows, f))) {
                throw new FieldPolicyException("EXPORT_DENIED");
            }
        }
        List<RenderedRow> rendered = new ArrayList<>();
        for (Row row : rows) {
            Set<String> keys = new LinkedHashSet<>();
            if (fields == null || fields.isEmpty()) {
                keys.addAll(row.values().keySet());
            } else {
                keys.addAll(fields);
            }
            Map<String, String> out = new LinkedHashMap<>();
            Map<String, List<String>> sources = new LinkedHashMap<>();
            for (String field : keys) {
                FieldResult result = evaluate(subject, resourceId, action, row, field);
                if (!"denied".equals(result.mode())) {
                    out.put(field, result.value());
                    sources.put(field, result.sources());
                }
            }
            rendered.add(new RenderedRow(row.id(), row.owner(), out, sources));
        }
        return new RenderedResult(List.copyOf(rendered));
    }

    /** 写入检查：额外管理字段、越权修改负责人、非本人或未授权字段一律拒绝，拒绝不改行。 */
    public synchronized Row update(String subject, String resourceId, String action, Row row, Map<String, String> patch) {
        if (row == null || patch == null || patch.isEmpty()) {
            throw new FieldPolicyException("INVALID_INPUT");
        }
        if (patch.keySet().stream().anyMatch(MANAGEMENT_FIELDS::contains)) {
            throw new FieldPolicyException("ADMIN_FIELD_REJECTED");
        }
        if (patch.containsKey("owner") && !Objects.equals(patch.get("owner"), row.owner())) {
            throw new FieldPolicyException("OWNER_CHANGE_FORBIDDEN");
        }
        if (!Objects.equals(row.owner(), subject)) {
            throw new FieldPolicyException("FORBIDDEN");
        }
        for (String field : patch.keySet()) {
            if ("owner".equals(field)) {
                continue;
            }
            if (!writable.contains(resourceId + "|" + action + "|" + field)) {
                throw new FieldPolicyException("FIELD_DENIED");
            }
        }
        Map<String, String> next = new LinkedHashMap<>(row.values());
        for (Map.Entry<String, String> entry : patch.entrySet()) {
            if (!"owner".equals(entry.getKey())) {
                next.put(entry.getKey(), entry.getValue());
            }
        }
        return new Row(row.id(), row.owner(), next);
    }

    private boolean isRestricted(String subject, String resourceId, String action, List<Row> rows, String field) {
        for (Row row : rows) {
            String mode = evaluate(subject, resourceId, action, row, field).mode();
            if (!"plaintext".equals(mode)) {
                return true;
            }
        }
        return false;
    }
}
