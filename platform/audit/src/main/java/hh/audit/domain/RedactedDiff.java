package hh.audit.domain;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * 脱敏差异值对象：敏感键与疑似秘密值在服务端统一替换为 [REDACTED]，
 * 对外只暴露不可变视图，业务调用方无法回写或读取原始敏感值。
 */
public final class RedactedDiff {
    public static final String MASK = "[REDACTED]";
    private static final int MAX_VALUE_LENGTH = 512;
    private static final Pattern SENSITIVE_KEY = Pattern.compile(
            "(?i)(password|passwd|secret|token|authorization|credential|cookie|session|csrf|api[-_]?key)");
    private static final Pattern SENSITIVE_VALUE = Pattern.compile(
            "(?i)(password\\s*=|passwd\\s*=|secret\\s*=|token\\s*=|authorization\\s*:|credential\\s*=|csrf\\s*=|bearer\\s+[a-z0-9._~+/=-]+)");

    private final Map<String, String> changes;

    private RedactedDiff(Map<String, String> changes) {
        this.changes = Collections.unmodifiableMap(new LinkedHashMap<>(changes));
    }

    /** 对原始差异逐项脱敏；键命中敏感模式或值疑似携带秘密时一律遮蔽。 */
    public static RedactedDiff redact(Map<String, String> raw) {
        Map<String, String> safe = new LinkedHashMap<>();
        if (raw != null) {
            for (Map.Entry<String, String> entry : raw.entrySet()) {
                if (entry.getKey() == null) {
                    continue;
                }
                String key = entry.getKey().trim();
                if (key.isEmpty()) {
                    continue;
                }
                String value = entry.getValue() == null ? "" : entry.getValue();
                if (SENSITIVE_KEY.matcher(key).find() || SENSITIVE_VALUE.matcher(value).find()) {
                    safe.put(key, MASK);
                } else {
                    safe.put(key, value.length() > MAX_VALUE_LENGTH ? value.substring(0, MAX_VALUE_LENGTH) + "…" : value);
                }
            }
        }
        return new RedactedDiff(safe);
    }

    /** 只读差异映射；修改尝试直接抛出不可变集合异常。 */
    public Map<String, String> changes() {
        return changes;
    }

    /** 生成展示用脱敏差异文本，不包含任何原始敏感值。 */
    public String render() {
        if (changes.isEmpty()) {
            return "";
        }
        StringBuilder text = new StringBuilder();
        for (Map.Entry<String, String> entry : changes.entrySet()) {
            if (text.length() > 0) {
                text.append("; ");
            }
            text.append(entry.getKey()).append('=').append(entry.getValue());
        }
        return text.toString();
    }

    public boolean isEmpty() {
        return changes.isEmpty();
    }

    @Override
    public String toString() {
        return render();
    }
}
