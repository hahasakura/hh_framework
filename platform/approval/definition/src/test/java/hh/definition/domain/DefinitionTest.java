package hh.definition.domain;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.definition.domain.Definition.Action;
import hh.definition.domain.Definition.Actor;
import hh.definition.domain.Definition.ActorEligibility;
import hh.definition.domain.Definition.Approver;
import hh.definition.domain.Definition.Catalog;
import hh.definition.domain.Definition.DefinitionException;
import hh.definition.domain.Definition.DefinitionView;
import hh.definition.domain.Definition.Step;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class DefinitionTest {
    private static ActorEligibility eligibility() {
        Map<String, Approver> approvers = Map.of(
                "MEMBER:m1", new Approver("T1", true),
                "MEMBER:m2", new Approver("T1", true),
                "MEMBER:m3", new Approver("T1", false),
                "POSITION:pos1", new Approver("T1", true),
                "POSITION:posT2", new Approver("T2", true)
        );
        return (tenantId, type, assigneeId) -> approvers.get(type + ":" + assigneeId);
    }

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (DefinitionException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    private static List<Step> twoSteps() {
        return List.of(new Step(1, "MEMBER", "m1"), new Step(2, "POSITION", "pos1"));
    }

    @Test
    void ac01PublishTwoVersionsOldVersionQueryableEffectiveUsesLatestAndPublishedImmutable() {
        Definition definitions = Definition.open("T1");
        Actor admin = Actor.admin("T1");
        ActorEligibility eligibility = eligibility();

        DefinitionView draft1 = definitions.change(admin, "d1", "leave", twoSteps(), Action.DRAFT, 0L, eligibility);
        assertEquals(1, draft1.revision());
        assertEquals(1, draft1.version());
        assertEquals("DRAFT", draft1.status());

        // 草稿可修改，修订号保持不变
        List<Step> revised = List.of(new Step(1, "MEMBER", "m1"), new Step(2, "MEMBER", "m2"));
        DefinitionView draft1b = definitions.change(admin, "d1", "leave", revised, Action.DRAFT, 1L, eligibility);
        assertEquals(1, draft1b.revision());
        assertEquals(2, draft1b.version());
        assertEquals(2, draft1b.steps().size());

        DefinitionView published1 = definitions.change(admin, "d1", "leave", null, Action.PUBLISH, 2L, eligibility);
        assertEquals("PUBLISHED", published1.status());
        assertEquals(3, published1.version());
        assertEquals(1, published1.revision());

        // 已发布定义不可原地改写
        assertReason("IMMUTABLE_PUBLISHED",
                () -> definitions.change(admin, "d1", "leave", twoSteps(), Action.DRAFT, 3L, eligibility));
        assertEquals(published1, definitions.findById(admin, "d1").orElseThrow());

        // 同编码发布第二版，新申请使用最新有效版本
        DefinitionView draft2 = definitions.change(admin, "d2", "leave",
                List.of(new Step(1, "MEMBER", "m2")), Action.DRAFT, 0L, eligibility);
        assertEquals(2, draft2.revision());
        DefinitionView published2 = definitions.change(admin, "d2", "leave", null, Action.PUBLISH, 1L, eligibility);
        assertEquals("PUBLISHED", published2.status());
        assertEquals(2, published2.revision());
        assertEquals("d2", definitions.effective(admin, "leave").orElseThrow().id());

        // 旧版本仍可按编号和修订号取得
        DefinitionView oldById = definitions.findById(admin, "d1").orElseThrow();
        assertEquals(1, oldById.revision());
        assertEquals(revised, oldById.steps());
        assertEquals("d1", definitions.byRevision(admin, "leave", 1).orElseThrow().id());
        assertEquals("d2", definitions.byRevision(admin, "leave", 2).orElseThrow().id());
        Catalog catalog = definitions.list(admin);
        assertEquals(1, catalog.items().size());
        assertEquals("d2", catalog.items().get(0).id());
        assertEquals(1, catalog.affected());

        // 停用只拒新发起，原发布版本与存量引用仍可按编号取得
        DefinitionView disabled = definitions.change(admin, "d2", null, null, Action.DISABLE, 2L, eligibility);
        assertEquals("DISABLED", disabled.status());
        assertTrue(definitions.effective(admin, "leave").isEmpty());
        assertEquals("PUBLISHED", definitions.findById(admin, "d1").orElseThrow().status());
        assertEquals(0, definitions.list(admin).affected());
        assertReason("INVALID_STATE",
                () -> definitions.change(admin, "d2", null, null, Action.PUBLISH, disabled.version(), eligibility));
    }

    @Test
    void ac01DraftEditableVersionConflictRejectedAndMultipleCodesAffectedCount() {
        Definition definitions = Definition.open("T1");
        Actor manager = Actor.manager("T1");
        ActorEligibility eligibility = eligibility();
        DefinitionView draft = definitions.change(manager, "a1", "expense",
                List.of(new Step(1, "MEMBER", "m1")), Action.DRAFT, 0L, eligibility);
        // 旧版本覆盖拒绝且不产生额外修订
        assertReason("VERSION_CONFLICT",
                () -> definitions.change(manager, "a1", "expense",
                        List.of(new Step(1, "MEMBER", "m2")), Action.DRAFT, 0L, eligibility));
        assertEquals(1, definitions.findById(manager, "a1").orElseThrow().version());
        DefinitionView updated = definitions.change(manager, "a1", "expense",
                List.of(new Step(1, "MEMBER", "m2")), Action.DRAFT, 1L, eligibility);
        assertEquals(2, updated.version());
        assertReason("VERSION_CONFLICT",
                () -> definitions.change(manager, "a1", "expense", null, Action.PUBLISH, 1L, eligibility));
        assertEquals("DRAFT", definitions.findById(manager, "a1").orElseThrow().status());
        definitions.change(manager, "a1", "expense", null, Action.PUBLISH, 2L, eligibility);

        // 另一编码独立发布，目录统计有效定义数量
        definitions.change(manager, "b1", "asset", List.of(new Step(1, "MEMBER", "m1")),
                Action.DRAFT, 0L, eligibility);
        definitions.change(manager, "b1", "asset", null, Action.PUBLISH, 1L, eligibility);
        assertEquals(2, definitions.list(manager).items().size());
        assertEquals(2, definitions.list(manager).affected());
        assertEquals("a1", definitions.effective(manager, "expense").orElseThrow().id());
        assertEquals("b1", definitions.effective(manager, "asset").orElseThrow().id());
    }

    @Test
    void ac02EmptyCycleInvalidActorInactiveAndCrossTenantPositionRejected() {
        Definition definitions = Definition.open("T1");
        Actor admin = Actor.admin("T1");
        ActorEligibility eligibility = eligibility();

        assertReason("EMPTY_STEPS",
                () -> definitions.change(admin, "bad1", "leave", List.of(), Action.DRAFT, 0L, eligibility));
        // 重复序号形成环
        assertReason("CYCLE",
                () -> definitions.change(admin, "bad2", "leave",
                        List.of(new Step(1, "MEMBER", "m1"), new Step(1, "MEMBER", "m2")),
                        Action.DRAFT, 0L, eligibility));
        assertReason("INVALID_STEPS",
                () -> definitions.change(admin, "bad3", "leave",
                        List.of(new Step(1, "MEMBER", "m1"), new Step(3, "MEMBER", "m2")),
                        Action.DRAFT, 0L, eligibility));
        assertReason("INVALID_ACTOR_RULE",
                () -> definitions.change(admin, "bad4", "leave",
                        List.of(new Step(1, "ROLE", "m1")), Action.DRAFT, 0L, eligibility));
        assertReason("INVALID_ACTOR_RULE",
                () -> definitions.change(admin, "bad5", "leave",
                        List.of(new Step(1, "MEMBER", " ")), Action.DRAFT, 0L, eligibility));
        assertTrue(definitions.list(admin).items().isEmpty());

        // 无有效审批人与跨租户岗位在发布时拒绝，草稿保持未发布且版本不变
        definitions.change(admin, "inactive", "leave",
                List.of(new Step(1, "MEMBER", "m3")), Action.DRAFT, 0L, eligibility);
        assertReason("NO_ELIGIBLE_APPROVER",
                () -> definitions.change(admin, "inactive", "leave", null, Action.PUBLISH, 1L, eligibility));
        assertEquals("DRAFT", definitions.findById(admin, "inactive").orElseThrow().status());
        assertEquals(1, definitions.findById(admin, "inactive").orElseThrow().version());

        definitions.change(admin, "cross", "leave",
                List.of(new Step(1, "POSITION", "posT2")), Action.DRAFT, 0L, eligibility);
        assertReason("CROSS_TENANT_ACTOR",
                () -> definitions.change(admin, "cross", "leave", null, Action.PUBLISH, 1L, eligibility));
        assertEquals("DRAFT", definitions.findById(admin, "cross").orElseThrow().status());

        // 缺少资格校验不能被当作无人自动通过
        definitions.change(admin, "ok", "leave", twoSteps(), Action.DRAFT, 0L, eligibility);
        assertReason("NO_ELIGIBLE_APPROVER",
                () -> definitions.change(admin, "ok", "leave", null, Action.PUBLISH, 1L, null));
        assertEquals("DRAFT", definitions.findById(admin, "ok").orElseThrow().status());
        assertFalse(definitions.effective(admin, "leave").isPresent());
        DefinitionView ok = definitions.change(admin, "ok", "leave", null, Action.PUBLISH, 1L, eligibility);
        assertEquals("PUBLISHED", ok.status());
    }

    @Test
    void ac02PermissionsCrossTenantReadAndInvalidStateRejected() {
        Definition definitions = Definition.open("T1");
        Actor admin = Actor.admin("T1");
        Actor member = Actor.member("T1");
        Actor other = Actor.admin("T2");
        ActorEligibility eligibility = eligibility();

        assertReason("FORBIDDEN",
                () -> definitions.change(member, "d1", "leave", twoSteps(), Action.DRAFT, 0L, eligibility));
        assertReason("CROSS_TENANT",
                () -> definitions.change(other, "d1", "leave", twoSteps(), Action.DRAFT, 0L, eligibility));
        assertReason("CROSS_TENANT", () -> definitions.list(other));
        assertReason("CROSS_TENANT", () -> definitions.findById(other, "d1"));

        DefinitionView draft = definitions.change(admin, "d1", "leave", twoSteps(), Action.DRAFT, 0L, eligibility);
        assertReason("VERSION_CONFLICT",
                () -> definitions.change(admin, "d1", "leave", null, Action.PUBLISH, 9L, eligibility));
        assertReason("INVALID_STATE",
                () -> definitions.change(admin, "d1", null, null, Action.DISABLE, draft.version(), eligibility));
        DefinitionView published = definitions.change(admin, "d1", "leave", null, Action.PUBLISH, 1L, eligibility);
        assertEquals("PUBLISHED", published.status());
        DefinitionView disabled = definitions.change(admin, "d1", null, null, Action.DISABLE, published.version(), eligibility);
        assertEquals("DISABLED", disabled.status());
        assertReason("INVALID_STATE",
                () -> definitions.change(admin, "d1", null, null, Action.DISABLE, disabled.version(), eligibility));
        assertEquals("DISABLED", definitions.findById(admin, "d1").orElseThrow().status());
    }
}
