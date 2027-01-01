package hh.catalog.domain;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * R01 统一能力目录与契约版本：生成确定且可检索的公开能力目录；公开操作与方法路径一一对应；
 * 内部路由、重复标识、未知操作与未声明的破坏性变更被阻断；公开包与生成文档不包含内部路径、私有模型或秘密引用，
 * 纯 API 样例不生成虚假菜单。
 */
public final class CapabilityVersion {
    public static final class CatalogException extends RuntimeException {
        private final String reason;
        public CatalogException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Operation(String id, String title, String method, String path, String summary, String version,
                            boolean publicApi, boolean destructive, boolean breakingDeclared, String sampleResponse) {
    }

    public record Catalog(String version, List<Operation> operations, String fingerprint) {
    }

    private static final Set<String> SECRET_MARKERS = Set.of("secret", "password", "private-model", "private model", "internal/", "internal ", "token=", "credential");

    /** 生成公开能力目录：确定性排序保证双次生成完全一致；仅暴露公开操作并保证标识与路径唯一。 */
    public static Catalog generate(List<Operation> input, String version) {
        if (input == null || input.isEmpty() || blank(version)) throw new CatalogException("INVALID_INPUT");
        Set<String> ids = new LinkedHashSet<>();
        Set<String> methodPaths = new LinkedHashSet<>();
        List<Operation> publicOps = new ArrayList<>();
        for (Operation op : input) {
            if (op == null) throw new CatalogException("UNKNOWN_OPERATION");
            if (blank(op.id()) || blank(op.method()) || blank(op.path()) || blank(op.title())) {
                throw new CatalogException("UNKNOWN_OPERATION");
            }
            String normalizedPath = op.path().trim().toLowerCase(Locale.ROOT);
            if (!ids.add(op.id())) throw new CatalogException("DUPLICATE_IDENTIFIER");
            if (op.destructive() && !op.breakingDeclared()) throw new CatalogException("UNDECLARED_BREAKING_CHANGE");
            String methodPath = op.method().trim().toUpperCase(Locale.ROOT) + " " + op.path().trim();
            if (!op.publicApi()) {
                continue;
            }
            // 内部路由不得进入公开目录（包括外部通过别名伪装的情况）
            if (normalizedPath.startsWith("/internal") || normalizedPath.contains("/internal/") || normalizedPath.startsWith("internal/")) {
                throw new CatalogException("INTERNAL_ROUTE_FORBIDDEN");
            }
            if (!methodPaths.add(methodPath)) throw new CatalogException("DUPLICATE_IDENTIFIER");
            if (containsPrivateReference(op.summary()) || containsPrivateReference(op.title()) || containsPrivateReference(op.sampleResponse())) {
                throw new CatalogException("PRIVATE_REFERENCE_FORBIDDEN");
            }
            publicOps.add(op);
        }
        publicOps.sort(Comparator.comparing(Operation::id));
        StringBuilder canonical = new StringBuilder(version).append('\n');
        for (Operation op : publicOps) {
            canonical.append(op.id()).append('|').append(op.method().toUpperCase(Locale.ROOT)).append('|')
                    .append(op.path()).append('|').append(op.title()).append('|').append(op.summary() == null ? "" : op.summary()).append('\n');
        }
        String fingerprint = sha256Hex(canonical.toString());
        return new Catalog(version, List.copyOf(publicOps), fingerprint);
    }

    /** 公开操作与调用方登记的方法路径一一对应；缺失、多余或路径不一致均阻断。 */
    public static void verifyMethodPaths(Catalog catalog, Map<String, String> declaredMethodPaths) {
        if (catalog == null || declaredMethodPaths == null) throw new CatalogException("INVALID_INPUT");
        if (catalog.operations().size() != declaredMethodPaths.size()) throw new CatalogException("OPERATION_PATH_MISMATCH");
        for (Operation op : catalog.operations()) {
            String declared = declaredMethodPaths.get(op.id());
            if (declared == null) throw new CatalogException("OPERATION_PATH_MISMATCH");
            String expected = op.method().trim().toUpperCase(Locale.ROOT) + " " + op.path().trim();
            if (!expected.equalsIgnoreCase(declared.trim())) throw new CatalogException("OPERATION_PATH_MISMATCH");
        }
    }

    /** 可检索目录：按关键字匹配标识、标题、方法、路径与摘要，确定性排序。 */
    public static List<Operation> search(Catalog catalog, String keyword) {
        if (catalog == null) throw new CatalogException("INVALID_INPUT");
        String q = keyword == null ? "" : keyword.trim().toLowerCase(Locale.ROOT);
        List<Operation> out = new ArrayList<>();
        for (Operation op : catalog.operations()) {
            String haystack = (op.id() + " " + op.title() + " " + op.method() + " " + op.path() + " " + (op.summary() == null ? "" : op.summary())).toLowerCase(Locale.ROOT);
            if (q.isEmpty() || haystack.contains(q)) out.add(op);
        }
        out.sort(Comparator.comparing(Operation::id));
        return out;
    }

    /** 纯 API 文档：仅输出接口表格，不生成任何虚假菜单/导航；公开文档再次校验无内部/私有/秘密引用。 */
    public static String toMarkdown(Catalog catalog) {
        if (catalog == null) throw new CatalogException("INVALID_INPUT");
        StringBuilder sb = new StringBuilder();
        sb.append("# 开放能力目录 ").append(catalog.version()).append("\n\n");
        sb.append("| 操作标识 | 方法 | 路径 | 版本 | 说明 |\n| --- | --- | --- | --- | --- |\n");
        for (Operation op : catalog.operations()) {
            if (containsPrivateReference(op.summary()) || containsPrivateReference(op.title())) {
                throw new CatalogException("PRIVATE_REFERENCE_FORBIDDEN");
            }
            sb.append("| ").append(op.id()).append(" | ").append(op.method().toUpperCase(Locale.ROOT)).append(" | ")
                    .append(op.path()).append(" | ").append(op.version() == null ? catalog.version() : op.version()).append(" | ")
                    .append(op.summary() == null ? "" : op.summary()).append(" |\n");
        }
        String doc = sb.toString();
        if (containsPrivateReference(doc)) throw new CatalogException("PRIVATE_REFERENCE_FORBIDDEN");
        return doc;
    }

    public static String sha256Hex(String text) {
        try {
            java.security.MessageDigest md = java.security.MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(text.getBytes(java.nio.charset.StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder();
            for (byte b : digest) hex.append(String.format("%02x", b));
            return hex.toString();
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static boolean containsPrivateReference(String value) {
        if (value == null) return false;
        String lower = value.toLowerCase(Locale.ROOT);
        for (String marker : SECRET_MARKERS) {
            if (lower.contains(marker)) return true;
        }
        return false;
    }

    private static boolean blank(String v) { return v == null || v.isBlank(); }
}
