package hh.catalog.domain;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;

/**
 * P04 BC-001 应用登记聚合根（纯领域，不依赖 JDBC/框架）。
 *
 * <p>入口 Application.register(entry, clientPolicy) → 返回版本递增的新聚合（ApplicationChanged 事实由应用层写发件箱/回执）。
 * 不变量：客户端池 ⊆ 产品池；回调/退出地址必须为 https 且不得跨入口冲突；禁止隐式/密码/客户端凭据授权；
 * 登录模式 DEFAULT/THEME/CUSTOM 中，THEME/CUSTOM 的入口地址必须已登记为可信，否则拒绝；未验证入口保持关闭。
 * 资源目录差异（CatalogRules.diff）校验未知功能、方法失配、未绑定接口、隐式删除与 100 项批量上限并给出规范化清单摘要。
 */
public final class Application {
    private Application() {
    }

    public enum RuleCode {
        INVALID, POOL_NOT_ALLOWED, CALLBACK_INVALID, CALLBACK_CONFLICT, GRANT_NOT_ALLOWED, UNTRUSTED_ENTRY,
        UNKNOWN_FEATURE, METHOD_MISMATCH, UNBOUND_INTERFACE, IMPLICIT_DELETE, BATCH_LIMIT, NOT_FOUND
    }

    public static final class RuleException extends RuntimeException {
        private final RuleCode code;

        public RuleException(RuleCode code, String message) {
            super(message);
            this.code = code;
        }

        public RuleCode code() {
            return code;
        }
    }

    /** 入口标识（环境 + 入口）。 */
    public record EntryId(String env, String entryId) {
        public EntryId {
            if (env == null || env.isBlank() || entryId == null || entryId.isBlank()) {
                throw new RuleException(RuleCode.INVALID, "env and entryId required");
            }
        }
    }

    /** 客户端策略：入口/客户端映射、回调、受众、范围、允许池与授权类型。 */
    public record ClientPolicy(String entryId, String clientId, String env, String kind, String appId,
                               List<String> callbacks, List<String> logoutUris, String audience,
                               List<String> scopes, List<String> poolIds, List<String> grants) {
        public ClientPolicy {
            if (entryId == null || entryId.isBlank() || clientId == null || clientId.isBlank()
                    || env == null || env.isBlank() || kind == null || !Set.of("BFF", "PUBLIC").contains(kind)) {
                throw new RuleException(RuleCode.INVALID, "invalid client identity");
            }
            callbacks = callbacks == null ? List.of() : List.copyOf(callbacks);
            logoutUris = logoutUris == null ? List.of() : List.copyOf(logoutUris);
            scopes = scopes == null ? List.of() : List.copyOf(scopes);
            poolIds = poolIds == null ? List.of() : List.copyOf(poolIds);
            grants = grants == null ? List.of() : List.copyOf(grants);
            for (String uri : callbacks) {
                if (!isTrustedShape(uri)) {
                    throw new RuleException(RuleCode.CALLBACK_INVALID, "callback must be exact https url");
                }
            }
            for (String uri : logoutUris) {
                if (!isTrustedShape(uri)) {
                    throw new RuleException(RuleCode.CALLBACK_INVALID, "logout uri must be exact https url");
                }
            }
            for (String grant : grants) {
                if (!"authorization_code".equals(grant) && !"refresh_token".equals(grant)) {
                    throw new RuleException(RuleCode.GRANT_NOT_ALLOWED, "grant not allowed: " + grant);
                }
            }
            if ("PUBLIC".equals(kind) && grants.stream().anyMatch(g -> !"authorization_code".equals(g))) {
                throw new RuleException(RuleCode.GRANT_NOT_ALLOWED, "public client only authorization_code");
            }
            if (poolIds.isEmpty()) {
                throw new RuleException(RuleCode.INVALID, "poolIds required");
            }
        }

        private static boolean isTrustedShape(String uri) {
            return uri != null && uri.startsWith("https://") && !uri.contains("*") && !uri.contains(" ")
                    && uri.length() > "https://".length() + 3;
        }
    }

    /** 产品聚合：产品、租户、池集合、登录模式、可信入口、客户端与启用状态（目录代次 generation）。 */
    public record App(String appId, String name, String ownerId, String tenantId, List<String> pools, String mode,
                      Set<String> trustedEntries, boolean enabled, long version, long generation,
                      List<ClientPolicy> clients) {
        public App {
            pools = List.copyOf(pools);
            trustedEntries = Set.copyOf(trustedEntries);
            clients = List.copyOf(clients);
        }
    }

    /** 领域入口：为产品登记入口与客户端策略；校验池子集、回调冲突、授权类型并提升版本。 */
    public static App register(App existing, String appId, String name, String ownerId, String tenantId,
                               List<String> pools, ClientPolicy policy) {
        if (appId == null || appId.isBlank() || name == null || name.isBlank() || ownerId == null
                || ownerId.isBlank() || tenantId == null || tenantId.isBlank() || pools == null || pools.isEmpty()) {
            throw new RuleException(RuleCode.INVALID, "app fields required");
        }
        if (policy == null) {
            throw new RuleException(RuleCode.INVALID, "client policy required");
        }
        if (policy.appId() != null && !policy.appId().isBlank() && !appId.equals(policy.appId())) {
            throw new RuleException(RuleCode.INVALID, "client app mismatch");
        }
        for (String pool : policy.poolIds()) {
            if (!pools.contains(pool)) {
                throw new RuleException(RuleCode.POOL_NOT_ALLOWED, "client pool not in product pools");
            }
        }
        if (existing != null) {
            if (!existing.tenantId().equals(tenantId)) {
                throw new RuleException(RuleCode.INVALID, "tenant mismatch");
            }
            for (ClientPolicy other : existing.clients()) {
                if (other.clientId().equals(policy.clientId()) && other.env().equals(policy.env())
                        && other.entryId().equals(policy.entryId())) {
                    throw new RuleException(RuleCode.INVALID, "entry already registered");
                }
                for (String callback : policy.callbacks()) {
                    if (other.callbacks().contains(callback)) {
                        throw new RuleException(RuleCode.CALLBACK_CONFLICT, "callback conflict with other entry");
                    }
                }
            }
        }
        List<ClientPolicy> clients = new ArrayList<>(existing == null ? List.of() : existing.clients());
        clients.add(new ClientPolicy(policy.entryId(), policy.clientId(), policy.env(), policy.kind(), appId,
                policy.callbacks(), policy.logoutUris(), policy.audience(), policy.scopes(), policy.poolIds(),
                policy.grants()));
        return new App(appId, name, ownerId, tenantId, pools,
                existing == null ? "DEFAULT" : existing.mode(),
                existing == null ? Set.of() : existing.trustedEntries(),
                existing == null || existing.enabled(),
                existing == null ? 1L : existing.version() + 1,
                existing == null ? 1L : existing.generation(),
                clients);
    }

    /**
     * 校验登录模式与可信入口：DEFAULT 走默认页；THEME/CUSTOM 仅接受已登记的精确 https 入口，未登记外域拒绝。
     * 返回生效模式。
     */
    public static String resolveTrustedEntry(String mode, Set<String> trustedEntries, String entryUrl) {
        if (mode == null) {
            throw new RuleException(RuleCode.INVALID, "mode required");
        }
        return switch (mode) {
            case "DEFAULT" -> "DEFAULT";
            case "THEME", "CUSTOM" -> {
                if (entryUrl == null || entryUrl.isBlank() || !entryUrl.startsWith("https://")
                        || !trustedEntries.contains(entryUrl)) {
                    throw new RuleException(RuleCode.UNTRUSTED_ENTRY, "entry url not registered as trusted");
                }
                yield mode;
            }
            default -> throw new RuleException(RuleCode.INVALID, "unsupported login mode");
        };
    }

    /** 资源输入/既有资源：菜单、页面、功能与 API 方法路径绑定。 */
    public record ResourceInput(String id, String kind, String name, String parentId, String httpMethod, String path,
                                boolean candidate) {
    }

    public record ExistingResource(String id, String kind, String name, String parentId, String httpMethod,
                                   String path, boolean candidate) {
    }

    /** 规范化目录差异：新增、删除、变更、受阻断项与清单摘要（按标识排序，稳定摘要）。 */
    public record Diff(List<String> added, List<String> removed, List<String> changed, List<String> blocked,
                       String manifestDigest) {
    }

    public static final Set<String> KINDS = Set.of("MENU", "PAGE", "FUNCTION", "API");
    public static final Set<String> METHODS = Set.of("GET", "POST", "PUT", "DELETE", "PATCH");
    public static final int BATCH_LIMIT = 100;

    /**
     * 规范化资源差异：先校验全部输入（批量上限、重复标识、未知功能、未绑定接口、方法失配），
     * 再检查隐式删除（既有项未出现在输入且未显式列入 removed 即拒绝），最后生成排序后的差异与清单摘要。
     */
    public static Diff diff(List<ExistingResource> existing, List<ResourceInput> inputs, List<String> removed) {
        List<ExistingResource> old = existing == null ? List.of() : existing;
        List<ResourceInput> in = inputs == null ? List.of() : inputs;
        List<String> rem = removed == null ? List.of() : removed;
        if (in.size() + rem.size() > BATCH_LIMIT) {
            throw new RuleException(RuleCode.BATCH_LIMIT, "batch exceeds " + BATCH_LIMIT);
        }
        Map<String, ExistingResource> oldById = new TreeMap<>();
        for (ExistingResource resource : old) {
            oldById.put(resource.id(), resource);
        }
        Map<String, ResourceInput> byId = new LinkedHashMap<>();
        for (ResourceInput input : in) {
            if (input == null || input.id() == null || input.id().isBlank() || input.kind() == null
                    || !KINDS.contains(input.kind()) || input.name() == null || input.name().isBlank()) {
                throw new RuleException(RuleCode.INVALID, "invalid resource entry");
            }
            if (byId.put(input.id(), input) != null) {
                throw new RuleException(RuleCode.INVALID, "duplicate resource id " + input.id());
            }
        }
        for (ResourceInput input : in) {
            if ("API".equals(input.kind())) {
                if (input.httpMethod() == null || input.httpMethod().isBlank() || input.path() == null
                        || input.path().isBlank() || input.parentId() == null || input.parentId().isBlank()) {
                    throw new RuleException(RuleCode.UNBOUND_INTERFACE, "api method/path/parent required");
                }
                if (!METHODS.contains(input.httpMethod())) {
                    throw new RuleException(RuleCode.METHOD_MISMATCH, "unsupported method " + input.httpMethod());
                }
                if (!input.path().startsWith("/")) {
                    throw new RuleException(RuleCode.UNBOUND_INTERFACE, "api path must start with /");
                }
                ResourceInput parent = byId.get(input.parentId());
                String parentKind = parent != null ? parent.kind()
                        : (oldById.containsKey(input.parentId()) ? oldById.get(input.parentId()).kind() : null);
                if (parentKind == null || !"FUNCTION".equals(parentKind)) {
                    throw new RuleException(RuleCode.UNKNOWN_FEATURE, "api references unknown feature");
                }
                ExistingResource same = oldById.get(input.id());
                if (same != null && (!same.httpMethod().equals(input.httpMethod())
                        || !same.path().equals(input.path()))) {
                    throw new RuleException(RuleCode.METHOD_MISMATCH, "method/path mismatch with bound api");
                }
            }
            ExistingResource same = oldById.get(input.id());
            if (same != null && !same.kind().equals(input.kind())) {
                throw new RuleException(RuleCode.INVALID, "resource kind change not allowed");
            }
        }
        for (String id : rem) {
            if (!oldById.containsKey(id)) {
                throw new RuleException(RuleCode.NOT_FOUND, "removed id not in catalog");
            }
        }
        for (String id : oldById.keySet()) {
            if (!byId.containsKey(id) && !rem.contains(id)) {
                throw new RuleException(RuleCode.IMPLICIT_DELETE, "implicit deletion of " + id);
            }
        }
        Set<String> removedSet = new TreeSet<>(rem);
        List<String> added = new ArrayList<>();
        List<String> changed = new ArrayList<>();
        StringBuilder canonical = new StringBuilder("v1\n");
        for (ResourceInput input : new ArrayList<>(byId.values())) {
            ExistingResource same = oldById.get(input.id());
            if (same == null) {
                added.add(input.id());
            } else if (!same.name().equals(input.name()) || !same.kind().equals(input.kind())
                    || !java.util.Objects.equals(same.parentId(), input.parentId())
                    || !java.util.Objects.equals(same.httpMethod(), input.httpMethod())
                    || !java.util.Objects.equals(same.path(), input.path())
                    || same.candidate() != input.candidate()) {
                changed.add(input.id());
            }
        }
        added.sort(String::compareTo);
        changed.sort(String::compareTo);
        for (String id : new TreeSet<>(byId.keySet())) {
            ResourceInput input = byId.get(id);
            canonical.append(id).append('|').append(input.kind()).append('|').append(input.name()).append('|')
                    .append(input.parentId() == null ? "-" : input.parentId()).append('|')
                    .append(input.httpMethod() == null ? "-" : input.httpMethod()).append('|')
                    .append(input.path() == null ? "-" : input.path()).append('|')
                    .append(input.candidate() ? "1" : "0").append('\n');
        }
        return new Diff(List.copyOf(added), List.copyOf(removedSet), List.copyOf(changed), List.of(),
                sha256Hex(canonical.toString()));
    }

    /** 属性更新：保留口径的规范化字符串形式（用于参数摘要）。 */
    public static String canonicalInput(ResourceInput input) {
        return input.id() + "|" + input.kind() + "|" + input.name() + "|"
                + (input.parentId() == null ? "-" : input.parentId()) + "|"
                + (input.httpMethod() == null ? "-" : input.httpMethod()) + "|"
                + (input.path() == null ? "-" : input.path()) + "|" + (input.candidate() ? "1" : "0");
    }

    /** 用于集合比较的紧凑视图。 */
    public static Set<String> idSet(List<String> ids) {
        return new LinkedHashSet<>(ids);
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException("sha256 unavailable", error);
        }
    }
}
