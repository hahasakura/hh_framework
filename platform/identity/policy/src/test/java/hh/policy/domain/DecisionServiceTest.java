package hh.policy.domain;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.policy.domain.DecisionService.DataScope;
import hh.policy.domain.DecisionService.Decision;
import hh.policy.domain.DecisionService.Doc;
import hh.policy.domain.DecisionService.Facts;
import hh.policy.domain.DecisionService.FieldPolicy;
import hh.policy.domain.DecisionService.PolicyRow;
import hh.policy.domain.DecisionService.QueryPage;
import hh.policy.domain.DecisionService.QueryRequest;
import hh.policy.domain.DecisionService.RequestContext;
import hh.policy.domain.DecisionService.RevokeResult;
import hh.policy.domain.DecisionService.ScopeKind;
import hh.policy.domain.DecisionService.UpdateResult;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/** P07 按动作记录范围集成测试：六类范围、统一决策/字段/查询/更新语义、去重分页汇总与代次门闩拒绝。 */
class DecisionServiceTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");
    private static final Instant END = T0.plus(Duration.ofDays(10));
    private static final String RES = "docList";
    private static final String READ = "doc.read";
    private static final String EDIT = "doc.edit";

    private DecisionService service;

    @BeforeEach
    void setUp() {
        service = new DecisionService();
        service.addPolicy(new PolicyRow("pol-read", "MEMBER", "m1", RES, READ, ScopeKind.TENANT_ALL, List.of("o1"),
                Set.of("title", "amount"), Set.of("secret"), T0, END, 1, true));
        service.addPolicy(new PolicyRow("pol-edit", "MEMBER", "m1", RES, EDIT, ScopeKind.SELF, List.of("o1"),
                Set.of("title"), Set.of(), T0, END, 2, true));
        service.addPolicy(new PolicyRow("pol-m2-org", "MEMBER", "m2", RES, READ, ScopeKind.ORGS, List.of("o1"),
                Set.of("title"), Set.of(), T0, END, 1, true));
        service.addPolicy(new PolicyRow("pol-role", "ROLE", "roleA", RES, READ, ScopeKind.ORGS, List.of("o1"),
                Set.of("title"), Set.of(), T0, END, 1, true));
        service.addPolicy(new PolicyRow("pol-dept", "MEMBER", "m4", RES, READ, ScopeKind.DEPT_AND_CHILDREN, List.of(),
                Set.of("title"), Set.of(), T0, END, 1, true));
    }

    private RequestContext ctx() {
        return service.context("ctx-1");
    }

    private Facts facts(String subject, String dept, String org, Set<String> roles, String action, Instant now,
                        Map<String, String> filters) {
        return new Facts(subject, dept, org, roles, Set.of(), RES, action, now, ctx(), filters);
    }

    private QueryRequest query(String subject, String dept, String org, String action, Map<String, String> filters,
                               String rawSql, int page, int size, Instant now) {
        return new QueryRequest(RES, action, subject, dept, org, Set.of(), Set.of(), filters, rawSql, page, size, now, ctx());
    }

    private static List<Doc> docs() {
        return List.of(
                new Doc(1, "m1", "d1", "o1", 10, List.of("t1")),
                new Doc(2, "m2", "d1", "o1", 20, List.of("t1", "t2")),
                new Doc(2, "m2", "d1", "o1", 20, List.of("t2")),
                new Doc(3, "m2", "d2", "o1", 30, List.of("t1")),
                new Doc(4, "m3", "d2", "o2", 40, List.of("t1")),
                new Doc(5, "m1", "d1", "o1", 50, List.of("t1")));
    }

    @Test
    void ac01MemberTenantReadAndSelfEditListDetailCountAndUpdateConsistent() {
        Decision read = service.authorize(facts("m1", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), null));
        assertTrue(read.allowed());
        assertEquals(1, read.scopes().size());
        assertEquals(ScopeKind.TENANT_ALL, read.scopes().get(0).kind());
        assertFalse(read.decisionId().isBlank());
        assertTrue(read.revision() > 0);
        QueryPage all = service.query(docs(), query("m1", "d1", "o1", READ, null, null, 1, 10, T0.plusSeconds(1)));
        assertEquals("ALLOW", all.reason());
        assertEquals(5, all.total());
        assertEquals(150, all.sum());
        // 详情/单条通过同一查询语义取同一范围；无权动作拒绝
        Decision noRule = service.authorize(facts("m1", "d1", "o1", Set.of(), "doc.delete", T0.plusSeconds(1), null));
        assertFalse(noRule.allowed());
        DataScope editScope = service.resolveDataScope(RES, EDIT, "m1", "d1", "o1", Set.of(), Set.of(), T0.plusSeconds(1), ctx());
        assertEquals(ScopeKind.SELF, editScope.scopes().get(0).kind());
        FieldPolicy fieldPolicy = service.resolveFieldPolicy(RES, EDIT, "m1", "d1", "o1", Set.of(), Set.of(), T0.plusSeconds(1), ctx());
        assertEquals(List.of("title"), fieldPolicy.visibleFields());
        // 仅本人可编辑：doc1 affected=1，doc2 越权 affected=0；不可见字段更新零行
        Doc doc1 = new Doc(1, "m1", "d1", "o1", 10, List.of("t1"));
        Doc doc2 = new Doc(2, "m2", "d1", "o1", 20, List.of("t1"));
        UpdateResult ok = service.update(doc1, RES, EDIT, "m1", "d1", "o1", Set.of(), Set.of(), Map.of("title", "新标题"), T0.plusSeconds(1), ctx());
        assertEquals(1, ok.affected());
        UpdateResult out = service.update(doc2, RES, EDIT, "m1", "d1", "o1", Set.of(), Set.of(), Map.of("title", "x"), T0.plusSeconds(1), ctx());
        assertEquals(0, out.affected());
        assertEquals("OUT_OF_SCOPE", out.reason());
        UpdateResult deniedField = service.update(doc1, RES, EDIT, "m1", "d1", "o1", Set.of(), Set.of(), Map.of("secret", "leak"), T0.plusSeconds(1), ctx());
        assertEquals(0, deniedField.affected());
        assertEquals("FIELD_DENIED", deniedField.reason());
    }

    @Test
    void ac02NoRuleAuthUnavailableFilterWidenAndCrossOrgRoleMixDenied() {
        Decision noRule = service.authorize(facts("m9", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), null));
        assertFalse(noRule.allowed());
        assertEquals("NO_POLICY", noRule.reason());
        service.setAuthAvailable(false);
        Decision unavailable = service.authorize(facts("m1", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), null));
        assertFalse(unavailable.allowed());
        assertEquals("AUTH_UNAVAILABLE", unavailable.reason());
        QueryPage deniedQuery = service.query(docs(), query("m1", "d1", "o1", READ, null, null, 1, 10, T0.plusSeconds(1)));
        assertEquals(0, deniedQuery.total());
        assertEquals("AUTH_UNAVAILABLE", deniedQuery.reason());
        service.setAuthAvailable(true);
        // 用户筛选扩大范围（m2 仅 o1，却筛选 o2）拒绝
        Decision widen = service.authorize(facts("m2", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), Map.of("orgId", "o2")));
        assertFalse(widen.allowed());
        assertEquals("FILTER_OUT_OF_SCOPE", widen.reason());
        // 跨组织角色混用：roleA 仅绑定 o1，在 o2 使用即拒绝
        Decision cross = service.authorize(facts("m2", "d1", "o2", Set.of("roleA"), READ, T0.plusSeconds(1), null));
        assertFalse(cross.allowed());
        assertEquals("CROSS_ORG_ROLE_MIX", cross.reason());
        // 部门及下级范围正常收窄
        QueryPage dept = service.query(docs(), new QueryRequest(RES, READ, "m4", "d1", "o1", Set.of(), Set.of(), null, null,
                1, 10, T0.plusSeconds(1), ctx()));
        assertEquals(3, dept.total()); // d1(1,2) 与 d1/子部门约定样本 d2 不属于 d1 前缀，故只算 d1 行
    }

    @Test
    void ac03FilterBeforePaginationSameScopeAndUpdateZeroRowsAndEmptyCountZero() {
        QueryPage page = service.query(docs(), query("m1", "d1", "o1", READ, Map.of("owner", "m2"), null, 1, 1, T0.plusSeconds(1)));
        assertEquals("ALLOW", page.reason());
        assertEquals(2, page.total()); // 去重后 m2 为 doc2/doc3
        assertEquals(50, page.sum());
        assertEquals(List.of(2L), page.primaryKeys());
        // 不接受前端 SQL
        QueryPage raw = service.query(docs(), query("m1", "d1", "o1", READ, null, "select * from docs", 1, 10, T0.plusSeconds(1)));
        assertEquals(0, raw.total());
        assertEquals("RAW_FILTER_REJECTED", raw.reason());
        // 范围为空时计数/汇总为 0
        QueryPage empty = service.query(docs(), query("m9", "d1", "o1", READ, null, null, 1, 10, T0.plusSeconds(1)));
        assertEquals(0, empty.total());
        assertEquals(0, empty.sum());
        assertEquals(List.of(), empty.primaryKeys());
        // 范围外更新影响行数为零
        UpdateResult update = service.update(new Doc(4, "m3", "d2", "o2", 40, List.of()), RES, EDIT, "m1", "d1", "o1",
                Set.of(), Set.of(), Map.of("title", "x"), T0.plusSeconds(1), ctx());
        assertEquals(0, update.affected());
        // 时间含起不含止：开始时刻允许，结束时刻拒绝
        assertTrue(service.authorize(facts("m1", "d1", "o1", Set.of(), READ, T0, null)).allowed());
        assertFalse(service.authorize(facts("m1", "d1", "o1", Set.of(), READ, END, null)).allowed());
    }

    @Test
    void ac04SnapshotTwoPagesSameTimestampDedupTotalsAndSummaryConsistent() {
        Instant snapshot = T0.plusSeconds(5);
        List<Long> allKeys = new ArrayList<>();
        long firstSum = -1;
        for (int p = 1; p <= 3; p++) {
            QueryPage page = service.query(docs(), query("m1", "d1", "o1", READ, null, null, p, 2, snapshot));
            assertEquals(5, page.total());
            if (firstSum < 0) {
                firstSum = page.sum();
            }
            assertEquals(150, firstSum);
            assertEquals(150, page.sum());
            allKeys.addAll(page.primaryKeys());
        }
        assertEquals(List.of(1L, 2L, 3L, 4L, 5L), allKeys);
        assertEquals(allKeys.size(), Set.copyOf(allKeys).size());
        // 重复主键不会重复计数/汇总
        QueryPage page = service.query(docs(), query("m1", "d1", "o1", READ, Map.of("owner", "m2"), null, 1, 10, snapshot));
        assertEquals(2, page.total());
        assertEquals(50, page.sum());
    }

    @Test
    void ec331StaleCacheDisabledDirectoryGateClosedUnknownVersionDenyAndRevokeAvailable() {
        Decision base = service.authorize(facts("m1", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), null));
        assertTrue(base.allowed());
        assertTrue(service.validateCached(base.decisionId(), ctx()).allowed());
        RequestContext before = ctx();
        service.advanceDirectoryVersion();
        Decision staleDir = service.validateCached(base.decisionId(), before);
        assertFalse(staleDir.allowed());
        assertEquals("STALE_DIRECTORY", staleDir.reason());
        RequestContext c2 = ctx();
        service.advanceBindingVersion();
        assertEquals("STALE_BINDING", service.validateCached(base.decisionId(), c2).reason());
        RequestContext c3 = ctx();
        service.closeGate();
        assertEquals("GATE_CLOSED", service.validateCached(base.decisionId(), c3).reason());
        assertFalse(service.authorize(facts("m1", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), null)).allowed());
        // 门闩关闭期间撤销通道仍可用
        RevokeResult revoke = service.revoke("ops-admin", base.decisionId(), c3);
        assertTrue(revoke.allowed());
        assertEquals("REVOKED", revoke.reason());
        service.reopenGate();
        RequestContext c4 = ctx();
        service.disableDirectory("o1");
        assertEquals("DIRECTORY_DISABLED", service.authorize(facts("m1", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), null)).reason());
        // 影响版本未知拒绝
        RequestContext unknown = new RequestContext("ctx-1", service.directoryVersion(), service.bindingVersion(),
                service.gateVersion(), false, null, null);
        Decision unk = service.authorize(new Facts("m1", "d1", "o1", Set.of(), Set.of(), RES, READ, T0.plusSeconds(1), unknown, null));
        assertFalse(unk.allowed());
        assertEquals("UNKNOWN_INFLUENCE_VERSION", unk.reason());
        assertTrue(c4 != null);
    }

    @Test
    void ec332P07_01DirectoryBindingGateEachGenerationRejectsAndClosedRemoveAllowed() {
        Decision base = service.authorize(facts("m1", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), null));
        assertTrue(base.allowed());
        RequestContext old = ctx();
        // directory 换代
        service.advanceDirectoryVersion();
        assertEquals("STALE_DIRECTORY", service.validateCached(base.decisionId(), old).reason());
        Facts staleDirFacts = new Facts("m1", "d1", "o1", Set.of(), Set.of(), RES, READ, T0.plusSeconds(1), old, null);
        assertEquals("STALE_DIRECTORY", service.authorize(staleDirFacts).reason());
        // binding 换代
        RequestContext afterDir = ctx();
        service.advanceBindingVersion();
        assertEquals("STALE_BINDING", service.validateCached(base.decisionId(), afterDir).reason());
        Facts staleBindFacts = new Facts("m1", "d1", "o1", Set.of(), Set.of(), RES, READ, T0.plusSeconds(1), afterDir, null);
        assertEquals("STALE_BINDING", service.authorize(staleBindFacts).reason());
        // gate 换代/关闭：读拒绝，关闭期间可撤销
        RequestContext afterBinding = ctx();
        service.closeGate();
        assertEquals("GATE_CLOSED", service.validateCached(base.decisionId(), afterBinding).reason());
        Facts closedFacts = new Facts("m1", "d1", "o1", Set.of(), Set.of(), RES, READ, T0.plusSeconds(1), afterBinding, null);
        assertEquals("GATE_CLOSED", service.authorize(closedFacts).reason());
        RevokeResult closedRemove = service.revoke("ops-admin", "grant-1", ctx());
        assertTrue(closedRemove.allowed());
        assertEquals("REVOKED", closedRemove.reason());
        service.reopenGate();
        assertTrue(service.authorize(facts("m1", "d1", "o1", Set.of(), READ, T0.plusSeconds(1), null)).allowed());
        assertTrue(service.revoke("ops-admin", "grant-2", ctx()).allowed());
        assertTrue(service.directoryVersion() > 1 && service.bindingVersion() > 1 && service.gateVersion() > 1);
    }
}
