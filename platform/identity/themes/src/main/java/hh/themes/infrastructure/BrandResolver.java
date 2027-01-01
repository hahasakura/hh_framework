package hh.themes.infrastructure;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * P12 发布受控登录主题：支持 DEFAULT、THEME、CUSTOM 三种入口并保证两个新浏览器首次访问各自出现正确品牌；
 * 应用侧只接收已解析的渲染模型、不接触凭据；主题资源缺失/过期、版本冲突、旧版本回退与错误入口均安全降级到默认；
 * 表单与验证在降级后仍可用；不可信租户选择、外部脚本与未经批准模板被拒；主题不得降低认证要求。
 */
public final class BrandResolver {
    public enum EntryMode { DEFAULT, THEME, CUSTOM }

    public static final class ThemeException extends RuntimeException {
        private final String reason;
        public ThemeException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Brand(String id, String name, String logoText, String primaryColor) {
    }

    public record Entry(EntryMode mode, String tenantId, String brandId, String themeId, int activeVersion,
                        int minVersion, String requiredAuthLevel, String defaultBrandId) {
    }

    public record ThemeResource(String themeId, int version, boolean approvedTemplate, String templateUrl,
                                Map<String, String> assets, boolean formEnabled, Map<String, String> validationRules,
                                String authLevel, Instant expiresAt) {
    }

    public record Resolution(String brandId, String brandName, String logoText, String primaryColor, String source,
                             boolean safeFallback, String fallbackReason, boolean formAvailable,
                             boolean validationAvailable, String authLevel, int themeVersion, boolean credentialsExposed) {
    }

    private static final Map<String, Brand> BRANDS = Map.of(
            "default", new Brand("default", "HH 登录", "HH", "#1677ff"),
            "tenant-a", new Brand("tenant-a", "A 企业门户", "A", "#1677ff"),
            "tenant-b", new Brand("tenant-b", "B 企业门户", "B", "#722ed1"));

    private static final Map<String, Integer> AUTH_RANK = Map.of("PASSWORD", 1, "MFA", 2, "SSO_MFA", 3);

    private final Map<String, Entry> entries = new LinkedHashMap<>();
    private final Set<String> trustedTenants = new LinkedHashSet<>();
    private final Set<String> allowedTemplates = new LinkedHashSet<>();
    private final String baselineAuthLevel;

    public BrandResolver(String baselineAuthLevel) {
        if (!AUTH_RANK.containsKey(baselineAuthLevel)) throw new ThemeException("INVALID_AUTH_LEVEL");
        this.baselineAuthLevel = baselineAuthLevel;
    }

    public synchronized void registerEntry(String host, Entry entry) {
        if (host == null || host.isBlank() || entry == null) throw new ThemeException("INVALID_INPUT");
        entries.put(host, entry);
    }

    public synchronized void trustTenant(String tenantId) { trustedTenants.add(tenantId); }

    public synchronized void approveTemplate(String templateId) { allowedTemplates.add(templateId); }

    /** 解析入口品牌；browserId 仅作隔离标识，不读写共享会话/缓存，两个新浏览器互不影响。 */
    public synchronized Resolution resolve(String host, EntryMode mode, String tenantSelection, String browserId,
                                           ThemeResource resource, Instant now) {
        if (now == null) throw new ThemeException("INVALID_INPUT");
        Entry entry = entries.get(host);
        if (entry == null || entry.mode() != mode) {
            return fallback("WRONG_ENTRY", entry);
        }
        if (tenantSelection != null && !trustedTenants.contains(tenantSelection)) {
            throw new ThemeException("UNTRUSTED_TENANT");
        }
        if (tenantSelection != null && !tenantSelection.equals(entry.tenantId()) && mode != EntryMode.DEFAULT) {
            throw new ThemeException("UNTRUSTED_TENANT");
        }
        if (mode == EntryMode.DEFAULT) {
            return renderModel(entry.defaultBrandId(), "DEFAULT", false, "", 0, entry, Map.of(),
                    entry.requiredAuthLevel());
        }
        if (resource == null || resource.assets() == null || resource.assets().isEmpty()
                || !resource.assets().containsKey("css") || !resource.assets().containsKey("logo")) {
            // 主题资源缺失：回到安全默认样式，表单与验证保持可用
            return fallback("THEME_RESOURCE_MISSING", entry);
        }
        if (resource.templateUrl() != null && !resource.templateUrl().isBlank()
                && resource.templateUrl().matches("(?i).*(https?://|javascript:|@import).*")) {
            throw new ThemeException("EXTERNAL_SCRIPT_REJECTED");
        }
        for (Map.Entry<String, String> asset : resource.assets().entrySet()) {
            String value = String.valueOf(asset.getValue());
            if (value.matches("(?i).*(url\\s*\\(|@import|javascript:|https?://).*")) {
                throw new ThemeException("EXTERNAL_SCRIPT_REJECTED");
            }
        }
        if (!resource.approvedTemplate() || (resource.templateUrl() != null && !resource.templateUrl().isBlank()
                && !allowedTemplates.contains(resource.templateUrl()))) {
            throw new ThemeException("TEMPLATE_NOT_APPROVED");
        }
        if (!Objects.equals(resource.themeId(), entry.themeId())) {
            return fallback("THEME_MISMATCH", entry);
        }
        if (resource.version() > entry.activeVersion()) {
            return fallback("VERSION_CONFLICT", entry);
        }
        if (resource.version() < entry.activeVersion()) {
            // 旧版本回退：不得继续使用旧版本，降级安全默认
            return fallback("OLD_VERSION_ROLLBACK", entry);
        }
        if (resource.expiresAt() != null && !now.isBefore(resource.expiresAt())) {
            return fallback("THEME_EXPIRED", entry);
        }
        String themeAuth = resource.authLevel() == null || resource.authLevel().isBlank() ? baselineAuthLevel : resource.authLevel();
        if (!AUTH_RANK.containsKey(themeAuth) || AUTH_RANK.get(themeAuth) < AUTH_RANK.get(entry.requiredAuthLevel())) {
            // 主题不得降低认证要求
            throw new ThemeException("AUTH_REQUIREMENT_DOWNGRADE_REJECTED");
        }
        if (!resource.formEnabled() || resource.validationRules() == null || resource.validationRules().isEmpty()) {
            // 主题不得关闭表单或验证
            throw new ThemeException("AUTH_REQUIREMENT_DOWNGRADE_REJECTED");
        }
        return renderModel(entry.brandId(), mode == EntryMode.CUSTOM ? "CUSTOM" : "THEME", false, "",
                resource.version(), entry, resource.assets(), themeAuth);
    }

    /** 应用侧仅得到登录页渲染模型（品牌、样式资源与验证规则），不接触密码/秘钥等凭据。 */
    public String renderLoginPage(Resolution resolution) {
        if (resolution == null) throw new ThemeException("INVALID_INPUT");
        return "<form class=\"hh-login\" data-brand=\"" + resolution.brandId() + "\" data-auth=\""
                + resolution.authLevel() + "\">"
                + "<input name=\"identifier\" autocomplete=\"username\"/>"
                + "<input name=\"credential\" type=\"password\" value=\"\"/>"
                + "</form>";
    }

    private Resolution fallback(String reason, Entry entry) {
        // 降级到默认主题时仍保留入口要求的认证等级，避免安全降级降低认证要求
        String authLevel = entry == null ? baselineAuthLevel : entry.requiredAuthLevel();
        return new Resolution("default", "HH 登录", "HH", "#1677ff", "DEFAULT", true, reason,
                true, true, authLevel, 0, false);
    }

    private Resolution renderModel(String brandId, String source, boolean safeFallback, String reason,
                                   int themeVersion, Entry entry, Map<String, String> assets, String authLevel) {
        Brand brand = BRANDS.getOrDefault(brandId, BRANDS.get("default"));
        String color = assets.getOrDefault("primaryColor", brand.primaryColor());
        return new Resolution(brand.id(), brand.name(), brand.logoText(), color, source, safeFallback, reason,
                true, true, authLevel, themeVersion, false);
    }
}
