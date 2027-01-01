package hh.realtime.infrastructure;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * BC-010 实时通知入口（M03）：通过统一入口提供 SSE 通知与持久游标重连。
 *
 * <p>站内信持久序号是补读来源；断线重连后从游标之后完整补读，来源重复序号只保留一次，
 * 不重复计数也不扩大摘要。关闭实时功能时 SSE 返回手动刷新提示，仍可通过手动刷新读取收件箱；
 * 跨成员游标、已撤销 SSE 会话和跨租户访问均拒绝，普通 HTTP 刷新不依赖 SSE 会话状态。</p>
 */
public final class NoticeStream {
    /** 流会话身份；sessionRevoked=true 表示 SSE 会话已被撤销不能再接收。 */
    public record Actor(String tenantId, String memberId, boolean sessionRevoked) {
        public static Actor active(String tenantId, String memberId) {
            return new Actor(tenantId, memberId, false);
        }

        public static Actor revoked(String tenantId, String memberId) {
            return new Actor(tenantId, memberId, true);
        }
    }

    /** 持久的站内信通知记录；seq 为持久序号，summary 必须原样透传不追加内容。 */
    public record Notice(long seq, String tenantId, String memberId, String summary) {}

    /** 持久站内信来源端口；返回 afterSeq 之后的通知，允许返回重复序号由流入口去重。 */
    public interface NoticeSource {
        List<Notice> listAfter(String tenantId, String memberId, long afterSeq);
    }

    /** 绑定成员的游标：服务端签发，只允许所属成员用于重连或刷新。 */
    public record Cursor(String memberId, long seq) {
        public Cursor {
            if (memberId == null || memberId.isBlank()) throw new NoticeException("INVALID_CURSOR", "游标缺少成员");
            if (seq < 0) throw new NoticeException("INVALID_CURSOR", "游标序号不能为负");
        }

        public static Cursor initial(String memberId) {
            return new Cursor(memberId, 0);
        }
    }

    /** SSE 事件：只含持久序号和原始摘要。 */
    public record StreamEvent(long seq, String summary) {}

    /** 流/刷新结果：live 表示实时流开启，manualRefreshRequired 提示实时关闭时手动刷新。 */
    public record StreamResult(boolean live, Cursor cursor, List<StreamEvent> events,
                               int replayCount, boolean manualRefreshRequired) {
        public StreamResult {
            events = List.copyOf(events);
        }
    }

    /** 实时通知领域拒绝异常；reason 为稳定机器可读原因码。 */
    public static final class NoticeException extends RuntimeException {
        private final String reason;

        public NoticeException(String reason, String message) {
            super(message);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    private final String tenantId;
    private final NoticeSource source;

    private NoticeStream(String tenantId, NoticeSource source) {
        this.tenantId = tenantId;
        this.source = source;
    }

    /** 打开绑定租户与持久站内信来源的实时通知入口。 */
    public static NoticeStream open(String tenantId, NoticeSource source) {
        if (tenantId == null || tenantId.isBlank()) throw new NoticeException("INVALID_INPUT", "租户不能为空");
        if (source == null) throw new NoticeException("INVALID_INPUT", "持久通知来源不能为空");
        return new NoticeStream(tenantId.trim(), source);
    }

    public String tenantId() {
        return tenantId;
    }

    /**
     * 建立或重连 SSE 通知流：after=1 表示从持久序号 1 之后补读。
     * 实时关闭时不下发事件，返回 live=false 与手动刷新提示；普通 HTTP 刷新仍可读取。
     */
    public StreamResult connect(Actor actor, Cursor after, boolean liveEnabled) {
        Cursor cursor = validateStreamActor(actor, after);
        if (!liveEnabled) {
            return new StreamResult(false, cursor, List.of(), 0, true);
        }
        List<StreamEvent> events = replay(actor.tenantId(), actor.memberId(), cursor.seq());
        long nextSeq = events.isEmpty() ? cursor.seq() : events.get(events.size() - 1).seq();
        return new StreamResult(true, new Cursor(actor.memberId(), nextSeq), events, events.size(), false);
    }

    /**
     * 实时功能关闭时的手动刷新：复用同一成员游标与持久来源，断线期间消息完整补读且去重。
     */
    public StreamResult manualRefresh(Actor actor, Cursor after) {
        Cursor cursor = validateStreamActor(actor, after);
        List<StreamEvent> events = replay(actor.tenantId(), actor.memberId(), cursor.seq());
        long nextSeq = events.isEmpty() ? cursor.seq() : events.get(events.size() - 1).seq();
        return new StreamResult(false, new Cursor(actor.memberId(), nextSeq), events, events.size(), false);
    }

    /**
     * 普通 HTTP 收件箱刷新：不依赖 SSE 会话撤销状态，仍校验租户与成员游标归属，
     * 保证已撤销实时会话不影响普通 HTTP 入口读取本人持久消息。
     */
    public StreamResult httpRefresh(String tenantId, String memberId, Cursor after) {
        if (tenantId == null || memberId == null || !this.tenantId.equals(tenantId)) {
            throw new NoticeException("CROSS_TENANT", "不能跨租户刷新收件箱");
        }
        if (after == null) throw new NoticeException("INVALID_CURSOR", "缺少重连游标");
        if (!memberId.equals(after.memberId())) {
            throw new NoticeException("CROSS_MEMBER_CURSOR", "不能使用其他成员的游标");
        }
        List<StreamEvent> events = replay(tenantId, memberId, after.seq());
        long nextSeq = events.isEmpty() ? after.seq() : events.get(events.size() - 1).seq();
        return new StreamResult(false, new Cursor(memberId, nextSeq), events, events.size(), false);
    }

    /** SSE 合成帧：严格输出 `data: {"seq":n}` 后跟空行，不附加未声明字段。 */
    public static String sseFrame(long seq) {
        if (seq < 0) throw new NoticeException("INVALID_CURSOR", "SSE 序号不能为负");
        return "data: {\"seq\":" + seq + "}\n\n";
    }

    /** 从持久来源补读并按持久序号去重、排序，严格过滤租户与成员，摘要原样透传。 */
    private List<StreamEvent> replay(String tenantId, String memberId, long afterSeq) {
        List<Notice> notices = source.listAfter(tenantId, memberId, afterSeq);
        Map<Long, StreamEvent> unique = new LinkedHashMap<>();
        if (notices != null) {
            List<Notice> sorted = new ArrayList<>(notices);
            sorted.sort(Comparator.comparingLong(Notice::seq));
            for (Notice notice : sorted) {
                if (notice == null || notice.seq() <= afterSeq) continue;
                if (!this.tenantId.equals(notice.tenantId()) || !tenantId.equals(notice.tenantId())) continue;
                if (!memberId.equals(notice.memberId())) continue;
                if (unique.containsKey(notice.seq())) continue;
                unique.put(notice.seq(), new StreamEvent(notice.seq(), notice.summary()));
            }
        }
        return List.copyOf(unique.values());
    }

    private Cursor validateStreamActor(Actor actor, Cursor after) {
        if (actor == null || actor.tenantId() == null || actor.memberId() == null || actor.memberId().isBlank()) {
            throw new NoticeException("FORBIDDEN", "缺少流会话身份");
        }
        if (!tenantId.equals(actor.tenantId())) throw new NoticeException("CROSS_TENANT", "不能跨租户接收通知");
        if (actor.sessionRevoked()) throw new NoticeException("SESSION_REVOKED", "已撤销会话不能继续接收通知");
        if (after == null) throw new NoticeException("INVALID_CURSOR", "缺少重连游标");
        if (!actor.memberId().equals(after.memberId())) {
            throw new NoticeException("CROSS_MEMBER_CURSOR", "不能使用其他成员的游标");
        }
        return after;
    }
}
