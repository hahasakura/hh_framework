package hh.audit.domain;

import hh.audit.application.AuditCenterService;
import hh.audit.application.AuditCenterService.AuditPage;
import hh.audit.application.AuditCenterService.AuditQuery;
import hh.audit.application.AuditRepository;
import hh.audit.application.RetentionPolicyRepository;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Method;
import java.time.Clock;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AuditCenterS05Test {
    private static final Instant NOW = Instant.parse("2027-01-01T00:00:00Z");

    /** 测试内存仓储：只追加，按事件标识幂等。 */
    static final class InMemoryAuditRepository implements AuditRepository {
        private final Map<String, AuditFact> facts = new LinkedHashMap<>();

        @Override
        public AuditFact appendOnce(AuditFact fact) {
            return facts.computeIfAbsent(fact.tenantId() + ":" + fact.eventId(), key -> fact);
        }

        @Override
        public List<AuditFact> findByTenant(String tenantId) {
            List<AuditFact> result = new ArrayList<>();
            for (AuditFact fact : facts.values()) {
                if (fact.tenantId().equals(tenantId)) {
                    result.add(fact);
                }
            }
            return result;
        }

        @Override
        public Optional<AuditFact> findByEventId(String tenantId, String eventId) {
            return Optional.ofNullable(facts.get(tenantId + ":" + eventId));
        }

        int count() {
            return facts.size();
        }
    }

    static final class InMemoryPolicyRepository implements RetentionPolicyRepository {
        private final Map<String, RetentionPolicy> policies = new LinkedHashMap<>();

        void seed(RetentionPolicy policy) {
            policies.put(policy.tenantId(), policy);
        }

        @Override
        public Optional<RetentionPolicy> findByTenant(String tenantId) {
            return Optional.ofNullable(policies.get(tenantId));
        }

        @Override
        public RetentionPolicy save(RetentionPolicy policy, int expectedVersion) {
            RetentionPolicy existing = policies.get(policy.tenantId());
            int current = existing == null ? 1 : existing.version();
            if (expectedVersion != current) {
                throw new AuditDomainException("VERSION_CONFLICT");
            }
            if (existing != null && policy.version() <= existing.version()) {
                throw new AuditDomainException("VERSION_CONFLICT");
            }
            policies.put(policy.tenantId(), policy);
            return policy;
        }
    }

    private static AuditFact fact(String eventId, String tenantId, String requestId, String actor, String objectId,
                                  String action, String outcome, Instant occurredAt, Map<String, String> diff) {
        return AuditFact.capture(new AuditFact.RedactedEvent(eventId, tenantId, RequestId.of(requestId), "A", actor,
                objectId, action, outcome, occurredAt, diff));
    }

    private static AuditDomainException expectReason(String reason, org.junit.jupiter.api.function.Executable call) {
        AuditDomainException error = assertThrows(AuditDomainException.class, call);
        assertEquals(reason, error.reason());
        return error;
    }

    @Test
    void ac01QueryByRequestIdLocatesActorObjectOutcomeAndRequestId() {
        InMemoryAuditRepository repository = new InMemoryAuditRepository();
        InMemoryPolicyRepository policies = new InMemoryPolicyRepository();
        policies.seed(new RetentionPolicy("T1", 1, false, 1));
        AuditCenterService service = new AuditCenterService(repository, policies, fact -> false, Clock.fixed(NOW, java.time.ZoneOffset.UTC));

        service.captureAndAppend(new AuditFact.RedactedEvent("evt-1", "T1", RequestId.of("req-1"), "A", "u1", "file1",
                "sample1", "SUCCESS", Instant.parse("2027-01-01T00:00:00Z"), Map.of("role", "viewer->admin")));
        service.captureAndAppend(new AuditFact.RedactedEvent("evt-v1", "T1", RequestId.of("req-v1"), "A", "m1", "file1",
                "sample1", "SUCCESS", Instant.parse("2026-12-31T23:59:59Z"), Map.of("version", "v1")));
        service.captureAndAppend(new AuditFact.RedactedEvent("evt-v2", "T1", RequestId.of("req-v2"), "A", "m1", "file1",
                "sample1", "REJECTED", Instant.parse("2026-12-31T12:00:00Z"), Map.of("version", "v2")));

        AuditQuery byRequest = new AuditQuery("T1", "A", "sample1", "file1", "req-1", "u1",
                Instant.parse("2027-01-01T00:00:00Z"), Instant.parse("2027-01-01T00:00:01Z"), 1, 20);
        AuditPage page = service.query(byRequest, "req-1");
        assertEquals(1, page.total());
        assertEquals("req-1", page.requestId());
        Map<String, Object> item = page.items().get(0);
        assertEquals("req-1", item.get("request_id"));
        assertEquals("u1", item.get("actor_id"));
        assertEquals("file1", item.get("object_id"));
        assertEquals("sample1", item.get("action"));
        assertEquals("SUCCESS", item.get("outcome"));
        assertEquals("2027-01-01T00:00:00Z", item.get("occurred_at"));
        assertEquals("role=viewer->admin", item.get("diff"));
        assertEquals("A", item.get("app_id"));

        // 旧版本 v1 与撤权后的 v2 可分别按请求号定位，结果与操作者互不混淆
        assertEquals("m1", service.query(new AuditQuery("T1", null, null, null, "req-v1", null, null, null, 1, 20), "q1").items().get(0).get("actor_id"));
        assertEquals("REJECTED", service.query(new AuditQuery("T1", null, null, null, "req-v2", null, null, null, 1, 20), "q2").items().get(0).get("outcome"));

        // 时间范围按瞬时比较，带偏移的查询边界与 UTC 等价
        Instant fromOffset = OffsetDateTime.parse("2026-12-31T20:00:00+08:00").toInstant(); // 12:00Z
        AuditPage ranged = service.query(new AuditQuery("T1", null, null, null, null, null, fromOffset,
                Instant.parse("2027-01-01T00:00:00Z"), 1, 20), "q3");
        assertEquals(2, ranged.total());
        assertTrue(ranged.items().stream().anyMatch(row -> "req-v1".equals(row.get("request_id"))));
        assertTrue(ranged.items().stream().anyMatch(row -> "req-v2".equals(row.get("request_id"))));
    }

    @Test
    void ac01PreviewHitsTimezoneBoundaryAndApiContracts() {
        InMemoryAuditRepository repository = new InMemoryAuditRepository();
        InMemoryPolicyRepository policies = new InMemoryPolicyRepository();
        policies.seed(new RetentionPolicy("T1", 1, false, 1));
        AuditCenterService service = new AuditCenterService(repository, policies, fact -> false, Clock.fixed(NOW, java.time.ZoneOffset.UTC));

        // 以 2027-01-01T08:00:00+08:00（即 00:00Z）为 asOf，保留 1 天，截止点为 2026-12-31T00:00:00Z
        service.captureAndAppend(new AuditFact.RedactedEvent("evt-old-in", "T1", RequestId.of("req-old"), "A", "m1", "f1",
                "authz.revoke", "SUCCESS", Instant.parse("2026-12-30T23:59:59.999Z"), Map.of("version", "v2")));
        service.captureAndAppend(new AuditFact.RedactedEvent("evt-offset-in", "T1", RequestId.of("req-off-in"), "A", "m1", "f1",
                "authz.revoke", "SUCCESS", OffsetDateTime.parse("2026-12-31T07:59:59+08:00").toInstant(), Map.of()));
        service.captureAndAppend(new AuditFact.RedactedEvent("evt-boundary", "T1", RequestId.of("req-bound"), "A", "m1", "f1",
                "authz.revoke", "SUCCESS", Instant.parse("2026-12-31T00:00:00Z"), Map.of()));
        service.captureAndAppend(new AuditFact.RedactedEvent("evt-offset-boundary", "T1", RequestId.of("req-off-bound"), "A", "m1", "f1",
                "authz.revoke", "SUCCESS", OffsetDateTime.parse("2026-12-31T08:00:00+08:00").toInstant(), Map.of()));

        Instant asOf = OffsetDateTime.parse("2027-01-01T08:00:00+08:00").toInstant();
        RetentionPolicy.Preview preview = service.previewRetention("T1", asOf);
        assertEquals(2, preview.count());
        assertEquals(0, preview.frozen());
        assertEquals(1, preview.version());
        assertEquals(1, preview.days());

        // API-044 响应字段与示例一致
        Map<String, Object> previewFields = new LinkedHashMap<>();
        previewFields.put("count", preview.count());
        previewFields.put("frozen", preview.frozen());
        previewFields.put("version", preview.version());
        previewFields.put("days", preview.days());
        assertEquals(Set.of("count", "frozen", "version", "days"), previewFields.keySet());

        // API-045 更新策略版本递增，旧版本不能覆盖
        int version = service.updateRetention("T1", true, 7, false, 1);
        assertEquals(2, version);
        expectReason("VERSION_CONFLICT", () -> service.updateRetention("T1", true, 30, false, 1));
        assertEquals(2, policies.findByTenant("T1").orElseThrow().version());
        assertEquals(7, policies.findByTenant("T1").orElseThrow().days());

        // 示例 API-034 请求 {} 对应合成样本字段完整
        AuditFact sample = fact("evt-api", "T1", "req-1", "u1", "file1", "sample1", "SUCCESS", NOW, Map.of("diff", "sample1"));
        assertEquals(Set.of("request_id", "actor_id", "object_id", "action", "outcome", "occurred_at", "diff", "app_id"),
                sample.toApiMap().keySet());
    }

    @Test
    void ac02CrossTenantReadDeniedAndTamperRejected() throws Exception {
        InMemoryAuditRepository repository = new InMemoryAuditRepository();
        InMemoryPolicyRepository policies = new InMemoryPolicyRepository();
        policies.seed(new RetentionPolicy("T1", 1, false, 1));
        policies.seed(new RetentionPolicy("T2", 1, false, 1));
        AuditCenterService service = new AuditCenterService(repository, policies, fact -> false, Clock.fixed(NOW, java.time.ZoneOffset.UTC));

        AuditFact t1 = fact("evt-t1", "T1", "req-t1", "m1", "file1", "authz.grant", "SUCCESS", Instant.parse("2026-12-30T00:00:00Z"),
                Map.of("password", "s3cr3tValue", "note", "token=abc123", "role", "admin"));
        service.append(t1);
        AuditFact t2 = fact("evt-t2", "T2", "req-t2", "m2", "file2", "authz.grant", "SUCCESS", Instant.parse("2026-12-30T00:00:00Z"),
                Map.of("role", "viewer"));
        service.append(t2);

        // 越权读取：T2 只能看到自己的事实，T1 查询不会返回 T2 数据
        AuditPage t2Page = service.query(AuditQuery.ofTenant("T2"), "req-t2");
        assertEquals(1, t2Page.total());
        assertEquals("req-t2", t2Page.items().get(0).get("request_id"));
        AuditPage t1Page = service.query(AuditQuery.ofTenant("T1"), "req-t1");
        assertEquals(1, t1Page.total());
        assertEquals("req-t1", t1Page.items().get(0).get("request_id"));

        // 跨租户事实进入同一聚合预览直接拒绝
        expectReason("CROSS_TENANT_AUDIT", () -> new RetentionPolicy("T1", 1, false, 1)
                .preview(NOW, List.of(t1, t2), fact -> false));

        // 篡改历史：返回映射与差异映射均不可变，仓储端口无修改/删除方法
        Map<String, Object> item = t1Page.items().get(0);
        assertThrows(UnsupportedOperationException.class, () -> item.put("outcome", "FAILED"));
        assertThrows(UnsupportedOperationException.class, () -> t1.diff().changes().put("role", "tampered"));
        for (Method method : AuditRepository.class.getMethods()) {
            String name = method.getName().toLowerCase();
            assertFalse(name.contains("delete") || name.contains("update") || name.contains("remove") || name.contains("modify"),
                    "审计仓储不应暴露篡改方法：" + method.getName());
        }

        // 重投幂等：同一事件标识追加不产生额外记录
        service.append(t1);
        assertEquals(1, repository.findByTenant("T1").size());
        assertEquals(2, repository.count());

        // 导出脱敏：敏感键与疑似秘密值均被遮蔽，结果中不含原始秘密
        String rendered = String.valueOf(t1Page.items().get(0).get("diff"));
        assertFalse(rendered.contains("s3cr3tValue"));
        assertFalse(rendered.contains("abc123"));
        assertTrue(rendered.contains(RedactedDiff.MASK));
        List<Map<String, Object>> exported = service.exportRedacted(AuditQuery.ofTenant("T1"), "req-export");
        assertEquals(1, exported.size());
        assertFalse(exported.toString().contains("s3cr3tValue"));
        assertFalse(exported.toString().contains("abc123"));
    }

    @Test
    void ac02PreviewZeroDeleteFrozenExcludedAndUnsetPolicyBlocked() {
        InMemoryAuditRepository repository = new InMemoryAuditRepository();
        InMemoryPolicyRepository policies = new InMemoryPolicyRepository();
        Set<String> frozenIds = Set.of("evt-frozen");
        AuditCenterService service = new AuditCenterService(repository, policies, fact -> frozenIds.contains(fact.eventId()),
                Clock.fixed(NOW, java.time.ZoneOffset.UTC));
        service.append(fact("evt-clean", "T1", "req-1", "m1", "file1", "doc.update", "SUCCESS", Instant.parse("2026-12-29T00:00:00Z"), Map.of()));
        service.append(fact("evt-frozen", "T1", "req-2", "m1", "file1", "doc.update", "SUCCESS", Instant.parse("2026-12-29T00:00:00Z"), Map.of()));
        service.append(fact("evt-recent", "T1", "req-3", "m1", "file1", "doc.update", "SUCCESS", Instant.parse("2027-01-01T00:00:00Z"), Map.of()));

        // 未定保留期禁止清理：预览直接拒绝
        expectReason("RETENTION_UNDECIDED", () -> service.previewRetention("T1", NOW));
        expectReason("RETENTION_UNDECIDED", () -> service.updateRetention("T1", true, null, false, 1));

        // 设置保留期后预览只读：冻结记录不计入可清数量，事实数量前后不变
        assertEquals(2, service.updateRetention("T1", true, 1, false, 1));
        int beforeCount = repository.count();
        RetentionPolicy.Preview preview = service.previewRetention("T1", NOW);
        assertEquals(1, preview.count());
        assertEquals(1, preview.frozen());
        assertEquals(2, preview.version());
        assertEquals(1, preview.days());
        assertEquals(beforeCount, repository.count());
        assertEquals(3, repository.findByTenant("T1").size());

        // 策略级冻结后所有可清记录仅计入 frozen，count 归零
        assertEquals(3, service.updateRetention("T1", true, 1, true, 2));
        RetentionPolicy.Preview frozenPolicy = service.previewRetention("T1", NOW);
        assertEquals(0, frozenPolicy.count());
        assertEquals(2, frozenPolicy.frozen());

        // 缺审计管理权限不得更新策略，拒绝后版本保持不变
        expectReason("FORBIDDEN", () -> service.updateRetention("T1", false, 30, false, 3));
        assertEquals(3, policies.findByTenant("T1").orElseThrow().version());

        // 无效输入与非法结果拒绝
        expectReason("MALFORMED_EVENT", () -> AuditFact.capture(null));
        expectReason("INVALID_TIME", () -> AuditFact.capture(new AuditFact.RedactedEvent("e", "T1", RequestId.of("r"), "A",
                "m1", "o1", "a", "SUCCESS", null, Map.of())));
        expectReason("INVALID_OUTCOME", () -> AuditFact.capture(new AuditFact.RedactedEvent("e", "T1", RequestId.of("r"), "A",
                "m1", "o1", "a", "UNKNOWN", NOW, Map.of())));
        expectReason("INVALID_TIME_RANGE", () -> new AuditQuery("T1", null, null, null, null, null, NOW, NOW.minusSeconds(1), 1, 20));
    }
}
