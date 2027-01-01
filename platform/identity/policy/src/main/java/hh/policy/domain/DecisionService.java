package hh.policy.domain;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;

/**
 * P07 按动作的记录范围决策入口（BC-004）：实现无权/本人/部门/部门及下级/指定组织/租户全部六类范围，
 * 统一 authorize、resolveDataScope、resolveFieldPolicy 输入输出；先硬拒绝再按动作合并匹配行范围，
 * 时间含起不含止；目录/绑定/门闩代次或影响版本未知时拒绝且关闭期间撤销通道可用；
 * 受限查询先过滤再分页/统计/导出，多值关联按主对象去重，列表/总数/汇总/更新共用同一授权条件。
 */
public final class DecisionService {
    public enum ScopeKind { NOBODY, SELF, DEPT, DEPT_AND_CHILDREN, ORGS, TENANT_ALL }

    public record Scope(String policyId, String actionId, ScopeKind kind, List<String> orgIds) {
    }

    public record PolicyRow(String policyId, String subjectKind, String subjectId, String resourceId, String actionId,
                            ScopeKind kind, List<String> orgIds, Set<String> allowedFields, Set<String> deniedFields,
                            Instant startsAt, Instant endsAt, long revision, boolean enabled) {
    }

    public record Facts(String subject, String deptId, String orgId, Set<String> roles, Set<String> groups,
                        String resourceId, String actionId, Instant now, RequestContext context,
                        Map<String, String> filters) {
    }

    /** 请求/缓存上下文：携带上下文标识与目录/绑定/门闩代次、决策修订及影响版本。 */
    public record RequestContext(String contextRef, long directoryVersion, long bindingVersion, long gateVersion,
                                 boolean gateClosed, Long influenceVersion, Long knownInfluenceVersion) {
    }

    public record Decision(String decisionId, boolean allowed, long revision, List<Scope> scopes, String reason) {
    }

    public record FieldPolicy(List<String> visibleFields, List<String> deniedFields, String reason) {
    }

    public record DataScope(String actionId, String resourceId, List<Scope> scopes, String reason) {
    }

    public record Doc(long id, String owner, String deptId, String orgId, long amount, List<String> tags) {
    }

    public record QueryRequest(String resourceId, String actionId, String subject, String deptId, String orgId,
                               Set<String> roles, Set<String> groups, Map<String, String> filters, String rawSql,
                               int page, int size, Instant now, RequestContext context) {
    }

    public record QueryPage(List<Doc> items, long total, long sum, List<Long> primaryKeys, String reason) {
    }

    public record UpdateResult(int affected, String reason) {
    }

    public record RevokeResult(boolean allowed, String reason) {
    }

    private static final int MAX_CACHED_DECISIONS = 4096;

    private final List<PolicyRow> policies = new ArrayList<>();
    private final Map<String, Decision> cache = new LinkedHashMap<>();
    private final Set<String> disabledDirectories = new LinkedHashSet<>();
    private long directoryVersion = 1;
    private long bindingVersion = 1;
    private long gateVersion = 1;
    private volatile boolean gateClosed = false;
    private volatile boolean authAvailable = true;
    private Long influenceVersion = 1L;
    private long decisionSeq = 0;
    private long revision = 1;

    public synchronized void addPolicy(PolicyRow row) {
        policies.add(row);
        revision++;
    }

    public synchronized void advanceDirectoryVersion() {
        directoryVersion++;
        revision++;
    }

    public synchronized void advanceBindingVersion() {
        bindingVersion++;
        revision++;
    }

    public synchronized void closeGate() {
        gateClosed = true;
        gateVersion++;
        revision++;
    }

    public synchronized void reopenGate() {
        gateClosed = false;
        gateVersion++;
        revision++;
    }

    public synchronized void disableDirectory(String orgId) {
        disabledDirectories.add(orgId);
        directoryVersion++;
        revision++;
    }

    public synchronized void setInfluenceVersion(Long version) {
        influenceVersion = version;
    }

    public synchronized void setAuthAvailable(boolean available) {
        authAvailable = available;
    }

    public synchronized long directoryVersion() {
        return directoryVersion;
    }

    public synchronized long bindingVersion() {
        return bindingVersion;
    }

    public synchronized long gateVersion() {
        return gateVersion;
    }

    public synchronized long revision() {
        return revision;
    }

    public synchronized RequestContext context(String contextRef) {
        return new RequestContext(contextRef, directoryVersion, bindingVersion, gateVersion, gateClosed,
                influenceVersion, influenceVersion);
    }

    /** 统一决策：硬拒绝优先（服务不可用/门闩/目录停用/代次或影响版本未知/跨组织角色/筛选越权），再按动作合并匹配行。 */
    public synchronized Decision authorize(Facts facts) {
        String decisionId = "dec-" + (++decisionSeq);
        String hardDeny = hardDeny(facts.subject(), facts.orgId(), facts.now(), facts.context());
        if (hardDeny != null) {
            Decision denied = new Decision(decisionId, false, revision, List.of(), hardDeny);
            remember(denied);
            return denied;
        }
        List<PolicyRow> matched = match(facts.resourceId(), facts.actionId(), facts.subject(), facts.roles(), facts.groups(), facts.now());
        if (matched.isEmpty()) {
            Decision denied = new Decision(decisionId, false, revision, List.of(), "NO_POLICY");
            remember(denied);
            return denied;
        }
        List<Scope> scopes = new ArrayList<>();
        long maxRevision = 0;
        for (PolicyRow row : matched) {
            // 跨组织角色混用：角色策略限定组织与当前操作组织不一致时拒绝，不得借角色跨组织拼范围
            if ("ROLE".equals(row.subjectKind()) && row.orgIds() != null && !row.orgIds().isEmpty()
                    && !row.orgIds().contains(facts.orgId())) {
                Decision denied = new Decision(decisionId, false, revision, List.of(), "CROSS_ORG_ROLE_MIX");
                remember(denied);
                return denied;
            }
            scopes.add(new Scope(row.policyId(), row.actionId(), row.kind(), List.copyOf(row.orgIds())));
            maxRevision = Math.max(maxRevision, row.revision());
        }
        // 用户筛选只能收窄不能扩大：筛选组织必须包含在解析出的范围内
        if (facts.filters() != null && facts.filters().containsKey("orgId")) {
            String requestedOrg = facts.filters().get("orgId");
            boolean covers = scopes.stream().anyMatch(s -> s.kind() == ScopeKind.TENANT_ALL
                    || ((s.kind() == ScopeKind.ORGS) && s.orgIds().contains(requestedOrg)));
            if (!covers && !(facts.orgId().equals(requestedOrg) && scopes.stream().anyMatch(s -> s.kind() == ScopeKind.SELF
                    || s.kind() == ScopeKind.DEPT || s.kind() == ScopeKind.DEPT_AND_CHILDREN))) {
                Decision denied = new Decision(decisionId, false, revision, List.of(), "FILTER_OUT_OF_SCOPE");
                remember(denied);
                return denied;
            }
        }
        Decision allowed = new Decision(decisionId, true, Math.max(maxRevision, revision), List.copyOf(scopes), "命中授权范围");
        remember(allowed);
        return allowed;
    }

    /** 记录决策缓存并在超限时淘汰最旧条目，避免长期运行无界增长；被淘汰的旧决策按未知拒绝。 */
    private void remember(Decision decision) {
        cache.put(decision.decisionId(), decision);
        while (cache.size() > MAX_CACHED_DECISIONS) {
            var iterator = cache.entrySet().iterator();
            iterator.next();
            iterator.remove();
        }
    }

    /** 旧缓存/旧代次决策核验：目录、绑定、门闩任一换代或影响版本未知即拒绝。 */
    public synchronized Decision validateCached(String decisionId, RequestContext ctx) {
        Decision cached = cache.get(decisionId);
        if (cached == null) {
            return new Decision(decisionId, false, revision, List.of(), "UNKNOWN_DECISION");
        }
        String deny = contextDeny(ctx);
        if (deny != null) {
            return new Decision(decisionId, false, revision, List.of(), deny);
        }
        return cached;
    }

    public synchronized DataScope resolveDataScope(String resourceId, String actionId, String subject, String deptId,
                                                   String orgId, Set<String> roles, Set<String> groups, Instant now,
                                                   RequestContext ctx) {
        Decision decision = authorize(new Facts(subject, deptId, orgId, roles, groups, resourceId, actionId, now, ctx, null));
        return new DataScope(actionId, resourceId, decision.scopes(), decision.reason());
    }

    public synchronized FieldPolicy resolveFieldPolicy(String resourceId, String actionId, String subject, String deptId,
                                                       String orgId, Set<String> roles, Set<String> groups, Instant now,
                                                       RequestContext ctx) {
        String hardDeny = hardDeny(subject, orgId, now, ctx);
        if (hardDeny != null) {
            return new FieldPolicy(List.of(), List.of(), hardDeny);
        }
        List<PolicyRow> matched = match(resourceId, actionId, subject, roles, groups, now);
        if (matched.isEmpty()) {
            return new FieldPolicy(List.of(), List.of(), "NO_POLICY");
        }
        for (PolicyRow row : matched) {
            // 与 authorize 保持一致：跨组织角色策略不得参与字段策略合并
            if ("ROLE".equals(row.subjectKind()) && row.orgIds() != null && !row.orgIds().isEmpty()
                    && !row.orgIds().contains(orgId)) {
                return new FieldPolicy(List.of(), List.of(), "CROSS_ORG_ROLE_MIX");
            }
        }
        Set<String> allowed = new LinkedHashSet<>();
        Set<String> denied = new LinkedHashSet<>();
        for (PolicyRow row : matched) {
            allowed.addAll(row.allowedFields());
            denied.addAll(row.deniedFields());
        }
        allowed.removeAll(denied);
        if (allowed.isEmpty()) {
            return new FieldPolicy(List.of(), List.copyOf(denied), "FIELD_DENIED");
        }
        return new FieldPolicy(List.copyOf(allowed), List.copyOf(denied), "按命中行合并字段策略");
    }

    /** 受限查询：硬拒绝→范围过滤→收窄筛选→按主键去重→稳定排序→总数/汇总→分页；不接受前端 SQL。 */
    public synchronized QueryPage query(List<Doc> docs, QueryRequest request) {
        if (request == null || request.context() == null) {
            return new QueryPage(List.of(), 0, 0, List.of(), "NO_CONTEXT");
        }
        if (request.rawSql() != null && !request.rawSql().isBlank()) {
            return new QueryPage(List.of(), 0, 0, List.of(), "RAW_FILTER_REJECTED");
        }
        if (request.page() < 1 || request.size() < 1) {
            return new QueryPage(List.of(), 0, 0, List.of(), "INVALID_PAGE");
        }
        Decision decision = authorize(new Facts(request.subject(), request.deptId(), request.orgId(), request.roles(),
                request.groups(), request.resourceId(), request.actionId(), request.now(), request.context(), request.filters()));
        if (!decision.allowed()) {
            return new QueryPage(List.of(), 0, 0, List.of(), decision.reason());
        }
        Map<Long, Doc> unique = new LinkedHashMap<>();
        for (Doc doc : docs) {
            if (doc != null && inScope(decision.scopes(), request, doc)) {
                // 多值关联按主对象去重
                unique.putIfAbsent(doc.id(), doc);
            }
        }
        Map<String, String> filters = request.filters() == null ? Map.of() : request.filters();
        List<Doc> filtered = new ArrayList<>();
        for (Doc doc : unique.values()) {
            if (filters.containsKey("owner") && !Objects.equals(filters.get("owner"), doc.owner())) {
                continue;
            }
            if (filters.containsKey("deptId") && !Objects.equals(filters.get("deptId"), doc.deptId())) {
                continue;
            }
            if (filters.containsKey("orgId") && !Objects.equals(filters.get("orgId"), doc.orgId())) {
                continue;
            }
            filtered.add(doc);
        }
        filtered.sort(Comparator.comparingLong(Doc::id));
        long total = filtered.size();
        long sum = filtered.stream().mapToLong(Doc::amount).sum();
        int from = Math.min((request.page() - 1) * request.size(), filtered.size());
        int to = Math.min(from + request.size(), filtered.size());
        List<Doc> page = List.copyOf(filtered.subList(from, to));
        List<Long> keys = page.stream().map(Doc::id).toList();
        return new QueryPage(page, total, sum, keys, "ALLOW");
    }

    /** 更新使用与查询同一范围语义：范围外或字段不可见时影响行数为零。 */
    public synchronized UpdateResult update(Doc doc, String resourceId, String actionId, String subject, String deptId,
                                            String orgId, Set<String> roles, Set<String> groups, Map<String, String> newValues,
                                            Instant now, RequestContext ctx) {
        Decision decision = authorize(new Facts(subject, deptId, orgId, roles, groups, resourceId, actionId, now, ctx, null));
        if (!decision.allowed()) {
            return new UpdateResult(0, decision.reason());
        }
        QueryRequest probe = new QueryRequest(resourceId, actionId, subject, deptId, orgId, roles, groups, null, null,
                1, 1, now, ctx);
        if (doc == null || !inScope(decision.scopes(), probe, doc)) {
            return new UpdateResult(0, "OUT_OF_SCOPE");
        }
        FieldPolicy fieldPolicy = resolveFieldPolicy(resourceId, actionId, subject, deptId, orgId, roles, groups, now, ctx);
        if (newValues != null && newValues.keySet().stream().anyMatch(f -> !fieldPolicy.visibleFields().contains(f))) {
            return new UpdateResult(0, "FIELD_DENIED");
        }
        return new UpdateResult(1, "APPLIED");
    }

    /** 撤销通道：即使门闩关闭或目录/绑定代次变化也保持可用。 */
    public synchronized RevokeResult revoke(String actor, String target, RequestContext ctx) {
        if (actor == null || actor.isBlank() || target == null || target.isBlank() || ctx == null) {
            return new RevokeResult(false, "INVALID_INPUT");
        }
        return new RevokeResult(true, "REVOKED");
    }

    private String hardDeny(String subject, String orgId, Instant now, RequestContext ctx) {
        if (subject == null || subject.isBlank() || now == null || ctx == null || ctx.contextRef() == null || ctx.contextRef().isBlank()) {
            return "NO_CONTEXT";
        }
        String contextDeny = contextDeny(ctx);
        if (contextDeny != null) {
            return contextDeny;
        }
        if (orgId != null && disabledDirectories.contains(orgId)) {
            return "DIRECTORY_DISABLED";
        }
        return null;
    }

    private String contextDeny(RequestContext ctx) {
        if (!authAvailable) {
            return "AUTH_UNAVAILABLE";
        }
        if (ctx.gateClosed() || gateClosed) {
            return "GATE_CLOSED";
        }
        if (ctx.influenceVersion() == null || ctx.knownInfluenceVersion() == null
                || !Objects.equals(ctx.influenceVersion(), ctx.knownInfluenceVersion())
                || !Objects.equals(influenceVersion, ctx.influenceVersion())) {
            return "UNKNOWN_INFLUENCE_VERSION";
        }
        if (ctx.directoryVersion() != directoryVersion) {
            return "STALE_DIRECTORY";
        }
        if (ctx.bindingVersion() != bindingVersion) {
            return "STALE_BINDING";
        }
        if (ctx.gateVersion() != gateVersion) {
            return "STALE_GATE";
        }
        return null;
    }

    private List<PolicyRow> match(String resourceId, String actionId, String subject, Set<String> roles,
                                  Set<String> groups, Instant now) {
        List<PolicyRow> matched = new ArrayList<>();
        for (PolicyRow row : policies) {
            if (!row.enabled() || !row.resourceId().equals(resourceId) || !row.actionId().equals(actionId)) {
                continue;
            }
            if (now.isBefore(row.startsAt()) || !now.isBefore(row.endsAt())) {
                continue; // 含起不含止
            }
            boolean subjectMatch = ("MEMBER".equals(row.subjectKind()) && row.subjectId().equals(subject))
                    || ("ROLE".equals(row.subjectKind()) && roles != null && roles.contains(row.subjectId()))
                    || ("GROUP".equals(row.subjectKind()) && groups != null && groups.contains(row.subjectId()));
            if (subjectMatch) {
                matched.add(row);
            }
        }
        return matched;
    }

    private boolean inScope(List<Scope> scopes, QueryRequest request, Doc doc) {
        if (scopes.isEmpty()) {
            return false;
        }
        for (Scope scope : scopes) {
            switch (scope.kind()) {
                case TENANT_ALL -> {
                    return true;
                }
                case SELF -> {
                    if (Objects.equals(request.subject(), doc.owner())) {
                        return true;
                    }
                }
                case DEPT -> {
                    if (Objects.equals(request.deptId(), doc.deptId())) {
                        return true;
                    }
                }
                case DEPT_AND_CHILDREN -> {
                    if (request.deptId() != null && (doc.deptId().equals(request.deptId())
                            || doc.deptId().startsWith(request.deptId() + "/"))) {
                        return true;
                    }
                }
                case ORGS -> {
                    if (scope.orgIds().contains(doc.orgId())) {
                        return true;
                    }
                }
                default -> {
                }
            }
        }
        return false;
    }
}
