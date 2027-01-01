package hh.messaging.domain;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.messaging.domain.InboxMessage.Actor;
import hh.messaging.domain.InboxMessage.InboxPage;
import hh.messaging.domain.InboxMessage.MessageException;
import hh.messaging.domain.InboxMessage.Recipient;
import hh.messaging.domain.InboxMessage.RecipientResolver;
import hh.messaging.domain.InboxMessage.SendResult;
import hh.messaging.domain.InboxMessage.TemplateView;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class InboxMessageTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");

    private static RecipientResolver resolver() {
        Map<String, Recipient> recipients = Map.of(
                "r1", new Recipient("r1", "T1", true, true),
                "r2", new Recipient("r2", "T1", true, true),
                "r3", new Recipient("r3", "T1", false, true),
                "r4", new Recipient("r4", "T2", true, true),
                "r5", new Recipient("r5", "T1", true, false)
        );
        return (tenantId, recipientId) -> {
            Recipient recipient = recipients.get(recipientId);
            if (recipient == null) return null;
            return recipient;
        };
    }

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (MessageException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01EventDeliveredToTwoRecipientsReadIndependentAndDuplicateRedeliveryDeduplicated() {
        InboxMessage messaging = InboxMessage.open("T1");
        Actor admin = Actor.admin("T1");
        Actor service = Actor.service("T1");
        messaging.saveTemplate(admin, "t1", "item1", "你好，{name}", List.of("name"), 0L);

        SendResult first = messaging.send(service, "t1", List.of("r1", "r2"),
                Map.of("name", "张三"), "evt-1", T0, resolver());
        assertEquals(2, first.accepted());
        assertEquals(0, first.duplicates());
        assertEquals(2, first.created().size());

        // 同一事件重复投递：按事件+接收人去重，无重复消息、未读数不叠加
        SendResult duplicate = messaging.send(service, "t1", List.of("r1", "r2"),
                Map.of("name", "张三"), "evt-1", T0.plusSeconds(5), resolver());
        assertEquals(0, duplicate.accepted());
        assertEquals(2, duplicate.duplicates());
        assertTrue(duplicate.created().isEmpty());

        Actor r1 = Actor.member("T1", "r1");
        Actor r2 = Actor.member("T1", "r2");
        InboxPage r1Page = messaging.inbox(r1, 0L, 20);
        InboxPage r2Page = messaging.inbox(r2, 0L, 20);
        assertEquals(1, r1Page.items().size());
        assertEquals(1, r2Page.items().size());
        assertEquals(1, r1Page.unread());
        assertEquals(1, r2Page.unread());
        assertEquals("你好，张三", r1Page.items().get(0).summary());

        // r1 标已读不影响 r2 的未读状态
        InboxMessage.ReadResult read = messaging.markRead(r1, r1Page.items().get(0).messageId());
        assertTrue(read.read());
        assertTrue(read.changed());
        assertEquals(0, read.unread());
        assertEquals(0, messaging.unreadCount(r1));
        assertEquals(1, messaging.unreadCount(r2));
        assertEquals(1, r2Page.unread());
        // 重复已读计数不变
        InboxMessage.ReadResult again = messaging.markRead(r1, r1Page.items().get(0).messageId());
        assertFalse(again.changed());
        assertEquals(0, again.unread());
        // 不能读取或标记他人的消息
        assertReason("FORBIDDEN_READ",
                () -> messaging.markRead(r2, r1Page.items().get(0).messageId()));
        assertEquals(1, messaging.unreadCount(r2));
    }

    @Test
    void ac01CursorPaginationAfterDedupeAndUnreadCountsStayConsistent() {
        InboxMessage messaging = InboxMessage.open("T1");
        Actor admin = Actor.admin("T1");
        Actor service = Actor.service("T1");
        messaging.saveTemplate(admin, "t1", "item1", "通知：{title}", List.of("title"), 0L);
        for (int i = 1; i <= 3; i++) {
            SendResult sent = messaging.send(service, "t1", List.of("r1"),
                    Map.of("title", "标题" + i), "evt-" + i, T0.plusSeconds(i), resolver());
            assertEquals(1, sent.accepted());
        }
        SendResult duplicate = messaging.send(service, "t1", List.of("r1"),
                Map.of("title", "标题2"), "evt-2", T0.plusSeconds(10), resolver());
        assertEquals(0, duplicate.accepted());
        assertEquals(1, duplicate.duplicates());

        Actor r1 = Actor.member("T1", "r1");
        InboxPage page1 = messaging.inbox(r1, 0L, 2);
        assertEquals(2, page1.items().size());
        assertEquals(3, page1.unread());
        assertEquals(2L, page1.cursor());
        InboxPage page2 = messaging.inbox(r1, page1.cursor(), 2);
        assertEquals(1, page2.items().size());
        assertEquals(3L, page2.cursor());
        assertEquals(3, page2.unread());
        InboxPage empty = messaging.inbox(r1, page2.cursor(), 2);
        assertTrue(empty.items().isEmpty());
        assertEquals(page2.cursor(), empty.cursor());

        InboxMessage.ReadResult read = messaging.markRead(r1, page1.items().get(0).messageId());
        assertTrue(read.changed());
        assertEquals(2, read.unread());
        InboxPage afterRead = messaging.inbox(r1, 0L, 2);
        assertTrue(afterRead.items().get(0).read());
        assertEquals(2, afterRead.unread());
        assertFalse(messaging.markRead(r1, page1.items().get(0).messageId()).changed());
    }

    @Test
    void ac01TemplateSaveAppendsVersionsAndSendUsesLatestVersion() {
        InboxMessage messaging = InboxMessage.open("T1");
        Actor admin = Actor.admin("T1");
        Actor service = Actor.service("T1");
        TemplateView v1 = messaging.saveTemplate(admin, "t1", "item1", "你好，{name}", List.of("name"), 0L);
        assertEquals(1, v1.revision());
        TemplateView v2 = messaging.saveTemplate(admin, "t1", "item1", "您好，{name}，{detail}",
                List.of("name", "detail"), 1L);
        assertEquals(2, v2.revision());
        assertEquals(1, messaging.templates(admin).size());
        assertEquals(2, messaging.templates(admin).get(0).revision());

        SendResult sent = messaging.send(service, "t1", List.of("r1"),
                Map.of("name", "Lee", "detail", "升级通知"), "evt-v2", T0, resolver());
        assertEquals(1, sent.accepted());
        assertEquals(2, sent.created().get(0).templateVersion());
        assertEquals("您好，Lee，升级通知", sent.created().get(0).summary());
        assertReason("VERSION_CONFLICT",
                () -> messaging.saveTemplate(admin, "t1", "item1", "旧版覆盖", List.of(), 1L));
        assertEquals(2, messaging.templates(admin).get(0).revision());
    }

    @Test
    void ac02MissingOrUndeclaredVariablesRejectWholeSendWithoutPartialDelivery() {
        InboxMessage messaging = InboxMessage.open("T1");
        Actor admin = Actor.admin("T1");
        Actor service = Actor.service("T1");
        messaging.saveTemplate(admin, "t1", "item1", "你好，{name}，{detail}", List.of("name", "detail"), 0L);

        // 缺变量整次拒绝，不产生任何收件消息
        assertReason("MISSING_VARIABLE",
                () -> messaging.send(service, "t1", List.of("r1", "r2"), Map.of("name", "Lee"),
                        "evt-missing", T0, resolver()));
        // 调用方额外传入未声明变量也拒绝，避免扩大摘要
        assertReason("UNDECLARED_VARIABLE",
                () -> messaging.send(service, "t1", List.of("r1"),
                        Map.of("name", "Lee", "detail", "x", "extra", "y"), "evt-extra", T0, resolver()));
        // 模板正文占位符未声明阻止发布
        assertReason("UNDECLARED_VARIABLE",
                () -> messaging.saveTemplate(admin, "t2", "item2", "你好，{name}，{unknown}", List.of("name"), 0L));
        assertTrue(messaging.templates(admin).stream().noneMatch(t -> t.id().equals("t2")));
        assertEquals(0, messaging.unreadCount(Actor.member("T1", "r1")));
        assertTrue(messaging.inbox(Actor.member("T1", "r1"), 0L, 20).items().isEmpty());
        assertEquals(0, messaging.inbox(Actor.member("T1", "r2"), 0L, 20).items().size());
    }

    @Test
    void ac02UnauthorizedRecipientDisabledMemberCrossTenantAndPermissionRejected() {
        InboxMessage messaging = InboxMessage.open("T1");
        Actor admin = Actor.admin("T1");
        Actor service = Actor.service("T1");
        messaging.saveTemplate(admin, "t1", "item1", "你好，{name}", List.of("name"), 0L);

        // 越权接收人（其他租户）、停用成员、不允许接收者都使整批失败，不向合法接收人部分投递
        assertReason("UNAUTHORIZED_RECIPIENT",
                () -> messaging.send(service, "t1", List.of("r1", "r4"), Map.of("name", "Lee"),
                        "evt-outsider", T0, resolver()));
        assertReason("RECIPIENT_DISABLED",
                () -> messaging.send(service, "t1", List.of("r1", "r3"), Map.of("name", "Lee"),
                        "evt-disabled", T0, resolver()));
        assertReason("UNAUTHORIZED_RECIPIENT",
                () -> messaging.send(service, "t1", List.of("r5"), Map.of("name", "Lee"),
                        "evt-forbidden", T0, resolver()));
        assertReason("UNAUTHORIZED_RECIPIENT",
                () -> messaging.send(service, "t1", List.of("unknown"), Map.of("name", "Lee"),
                        "evt-unknown", T0, resolver()));
        assertEquals(0, messaging.inbox(Actor.member("T1", "r1"), 0L, 20).items().size());

        // 无权限发送、无权限管理模板、跨租户读取与缺失本人身份均拒绝
        assertReason("FORBIDDEN",
                () -> messaging.send(Actor.member("T1", "r1"), "t1", List.of("r1"),
                        Map.of("name", "Lee"), "evt-member", T0, resolver()));
        assertReason("FORBIDDEN",
                () -> messaging.saveTemplate(service, "t1", "item1", "x", List.of(), 1L));
        assertReason("FORBIDDEN", () -> messaging.templates(service));
        assertReason("CROSS_TENANT", () -> messaging.templates(Actor.admin("T2")));
        assertReason("CROSS_TENANT",
                () -> messaging.inbox(Actor.member("T2", "r1"), 0L, 20));
        assertReason("CROSS_TENANT",
                () -> messaging.saveTemplate(Actor.admin("T2"), "tx", "c", "body", List.of(), 0L));
        assertReason("FORBIDDEN", () -> messaging.inbox(new Actor("T1", "member", null), 0L, 20));

        // 合法投递后，其他成员不能读取或标已读，未授权投递失败不改变历史
        SendResult ok = messaging.send(service, "t1", List.of("r1"), Map.of("name", "Lee"),
                "evt-ok", T0, resolver());
        assertEquals(1, ok.accepted());
        Actor r2 = Actor.member("T1", "r2");
        assertTrue(messaging.inbox(r2, 0L, 20).items().isEmpty());
        assertEquals(0, messaging.unreadCount(r2));
        assertReason("FORBIDDEN_READ", () -> messaging.markRead(r2, ok.created().get(0).messageId()));
        assertEquals(1, messaging.unreadCount(Actor.member("T1", "r1")));
    }
}
