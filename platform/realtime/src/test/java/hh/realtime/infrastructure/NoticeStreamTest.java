package hh.realtime.infrastructure;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.realtime.infrastructure.NoticeStream.Actor;
import hh.realtime.infrastructure.NoticeStream.Cursor;
import hh.realtime.infrastructure.NoticeStream.Notice;
import hh.realtime.infrastructure.NoticeStream.NoticeException;
import hh.realtime.infrastructure.NoticeStream.NoticeSource;
import hh.realtime.infrastructure.NoticeStream.StreamResult;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;

class NoticeStreamTest {
    private static NoticeSource sourceOf(List<Notice> notices) {
        return (tenantId, memberId, afterSeq) -> new ArrayList<>(notices);
    }

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (NoticeException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01DisconnectThreeMessagesReconnectReplaysAllWithoutDuplicates() {
        List<Notice> persisted = List.of(
                new Notice(1, "T1", "m1", "第一条通知"),
                new Notice(2, "T1", "m1", "第二条通知"),
                new Notice(3, "T1", "m1", "第三条通知")
        );
        NoticeStream stream = NoticeStream.open("T1", sourceOf(persisted));
        Actor m1 = Actor.active("T1", "m1");
        Cursor initial = Cursor.initial("m1");

        // 断线期间生成三条消息，重连后完整补读
        StreamResult reconnect = stream.connect(m1, initial, true);
        assertTrue(reconnect.live());
        assertEquals(3, reconnect.replayCount());
        assertEquals(List.of(1L, 2L, 3L), reconnect.events().stream().map(e -> e.seq()).toList());
        assertEquals("第一条通知", reconnect.events().get(0).summary());
        assertEquals(new Cursor("m1", 3), reconnect.cursor());
        assertEquals("data: {\"seq\":1}\n\n", NoticeStream.sseFrame(1));

        // 使用最新游标再次重连不重复补读
        StreamResult again = stream.connect(m1, reconnect.cursor(), true);
        assertEquals(0, again.replayCount());
        assertTrue(again.events().isEmpty());
        assertEquals(reconnect.cursor(), again.cursor());
        assertFalse(again.manualRefreshRequired());
    }

    @Test
    void ac01DuplicatePersistedSeqNotCountedAndLiveOffFallsBackToManualRefresh() {
        List<Notice> persisted = List.of(
                new Notice(1, "T1", "m1", "A"),
                new Notice(2, "T1", "m1", "B"),
                new Notice(2, "T1", "m1", "重复事件不应扩大摘要"),
                new Notice(3, "T1", "m1", "C")
        );
        NoticeStream stream = NoticeStream.open("T1", sourceOf(persisted));
        Actor m1 = Actor.active("T1", "m1");

        StreamResult live = stream.connect(m1, Cursor.initial("m1"), true);
        assertEquals(3, live.replayCount());
        assertEquals(3, live.events().size());
        assertEquals("B", live.events().get(1).summary());
        assertEquals(new Cursor("m1", 3), live.cursor());

        // 关闭实时功能：SSE 不下发事件，提示手动刷新收件箱
        StreamResult disabled = stream.connect(m1, Cursor.initial("m1"), false);
        assertFalse(disabled.live());
        assertTrue(disabled.events().isEmpty());
        assertTrue(disabled.manualRefreshRequired());
        assertEquals(0, disabled.replayCount());

        // 手动刷新仍可完整补读，重复序号不重复计数
        StreamResult manual = stream.manualRefresh(m1, disabled.cursor());
        assertEquals(3, manual.replayCount());
        assertEquals(new Cursor("m1", 3), manual.cursor());
        assertFalse(manual.manualRefreshRequired());
    }

    @Test
    void ac02CrossMemberCursorRejectedAndOwnStreamDoesNotLeakOtherMembers() {
        // 故意让来源返回其他成员消息，验证流入口自身按租户与成员过滤
        List<Notice> mixed = List.of(
                new Notice(1, "T1", "m1", "m1 私有"),
                new Notice(2, "T1", "m2", "m2 自己的消息"),
                new Notice(3, "T1", "m1", "m1 另一条")
        );
        NoticeStream stream = NoticeStream.open("T1", sourceOf(mixed));
        Actor m2 = Actor.active("T1", "m2");

        assertReason("CROSS_MEMBER_CURSOR", () -> stream.connect(m2, Cursor.initial("m1"), true));
        assertReason("CROSS_MEMBER_CURSOR", () -> stream.manualRefresh(m2, new Cursor("m1", 1)));
        assertReason("CROSS_MEMBER_CURSOR", () -> stream.httpRefresh("T1", "m2", Cursor.initial("m1")));

        StreamResult own = stream.connect(m2, Cursor.initial("m2"), true);
        assertEquals(1, own.replayCount());
        assertEquals(List.of(2L), own.events().stream().map(e -> e.seq()).toList());
        assertEquals("m2 自己的消息", own.events().get(0).summary());
        assertEquals(new Cursor("m2", 2), own.cursor());
    }

    @Test
    void ac02RevokedSessionCannotReceiveButOrdinaryHttpRefreshStillWorks() {
        List<Notice> persisted = List.of(
                new Notice(1, "T1", "m1", "A"),
                new Notice(2, "T1", "m1", "B"),
                new Notice(3, "T1", "m1", "C")
        );
        NoticeStream stream = NoticeStream.open("T1", sourceOf(persisted));
        Actor revoked = Actor.revoked("T1", "m1");

        assertReason("SESSION_REVOKED", () -> stream.connect(revoked, Cursor.initial("m1"), true));
        assertReason("SESSION_REVOKED", () -> stream.connect(revoked, Cursor.initial("m1"), false));
        assertReason("SESSION_REVOKED", () -> stream.manualRefresh(revoked, Cursor.initial("m1")));

        // 普通 HTTP 入口不依赖 SSE 会话撤销状态，仍可读取本人持久消息
        StreamResult http = stream.httpRefresh("T1", "m1", Cursor.initial("m1"));
        assertEquals(3, http.replayCount());
        assertEquals(List.of(1L, 2L, 3L), http.events().stream().map(e -> e.seq()).toList());
        assertEquals(new Cursor("m1", 3), http.cursor());

        assertReason("CROSS_TENANT",
                () -> stream.connect(Actor.active("T2", "m1"), Cursor.initial("m1"), true));
        assertReason("CROSS_TENANT",
                () -> stream.httpRefresh("T2", "m1", Cursor.initial("m1")));
    }
}
