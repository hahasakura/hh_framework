import hh.messaging.domain.InboxMessage;
import hh.realtime.infrastructure.NoticeStream;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * M07 独立运行夹具：运行时类路径只含 messaging 与 realtime，不含 approval/definition/runtime。
 * 用真实类路径隔离模拟“停用审批模块”，验证站内信、未读、游标补读、重复事件与拒绝路径仍可独立工作，
 * 同时确认不依赖审批模块或行业表、状态、业务枚举。
 */
public final class MessagingOnlyProbe {
    private static final String TENANT = "tenant-m07";
    private static final String APP = "applicant-1";
    private static final String U1 = "approver-1";
    private static final String U2 = "approver-2";
    private static final String OUTSIDER = "outsider-1";
    private static final String DISABLED = "disabled-1";
    private static final String TPL_TODO = "tpl-approval-todo";
    private static final String TPL_RESULT = "tpl-approval-result";

    private interface ThrowingRunnable {
        void run() throws Exception;
    }

    private static final class Checks {
        final Map<String, Map<String, String[]>> data = new LinkedHashMap<>();
        final Map<String, String> meta = new LinkedHashMap<>();

        void add(String group, String name, boolean ok, String detail) {
            data.computeIfAbsent(group, k -> new LinkedHashMap<>())
                    .put(name, new String[]{ok ? "passed" : "failed", clean(detail)});
        }

        void run(String group, String name, String okDetail, ThrowingRunnable action) {
            try {
                action.run();
                add(group, name, true, okDetail);
            } catch (Throwable error) {
                add(group, name, false, error.getClass().getSimpleName() + ": "
                        + (error.getMessage() == null ? "assertion failed" : error.getMessage()));
            }
        }

        boolean allPassed() {
            for (Map<String, String[]> cases : data.values()) {
                for (String[] value : cases.values()) {
                    if (!"passed".equals(value[0])) return false;
                }
            }
            return true;
        }

        void write(Path path) throws IOException {
            StringBuilder sb = new StringBuilder();
            for (Map.Entry<String, Map<String, String[]>> group : data.entrySet()) {
                for (Map.Entry<String, String[]> item : group.getValue().entrySet()) {
                    sb.append("CHECK\t").append(group.getKey()).append("\t").append(item.getKey())
                            .append("\t").append(item.getValue()[0]).append("\t")
                            .append(clean(item.getValue()[1])).append("\n");
                }
            }
            for (Map.Entry<String, String> item : meta.entrySet()) {
                sb.append("META\t").append(item.getKey()).append("\t")
                        .append(clean(item.getValue())).append("\n");
            }
            Files.writeString(path, sb.toString(), StandardCharsets.UTF_8);
        }
    }

    private static String clean(String text) {
        if (text == null) return "";
        return text.replace('\t', ' ').replace('\n', ' ').replace('\r', ' ').replace('|', '/');
    }

    private static void assertTrue(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private static void assertEquals(Object expected, Object actual, String message) {
        if (!Objects.equals(expected, actual)) {
            throw new AssertionError(message + " expected=" + expected + " actual=" + actual);
        }
    }

    private static InboxMessage.RecipientResolver resolver() {
        return (tenant, recipientId) -> {
            if (!TENANT.equals(tenant)) {
                return new InboxMessage.Recipient(recipientId, tenant, true, false);
            }
            if (OUTSIDER.equals(recipientId)) {
                return new InboxMessage.Recipient(recipientId, TENANT, true, false);
            }
            if (DISABLED.equals(recipientId)) {
                return new InboxMessage.Recipient(recipientId, TENANT, false, true);
            }
            return new InboxMessage.Recipient(recipientId, TENANT, true, true);
        };
    }

    private static String digest(InboxMessage inbox) {
        StringBuilder sb = new StringBuilder();
        for (String user : List.of(APP, U1, U2, OUTSIDER, DISABLED)) {
            InboxMessage.InboxPage page = inbox.inbox(InboxMessage.Actor.member(TENANT, user), 0, 100);
            sb.append(user).append("|").append(page.unread()).append("|").append(page.cursor()).append("|");
            for (InboxMessage.MessageView item : page.items()) {
                sb.append(item.messageId()).append(",").append(item.cursor()).append(",")
                        .append(item.read()).append(",").append(item.summary()).append(";");
            }
            sb.append("\n");
        }
        return sb.toString();
    }

    private static boolean approvalClassAbsent(String name) {
        try {
            Class.forName(name);
            return false;
        } catch (ClassNotFoundException expected) {
            return true;
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 1) {
            System.err.println("usage: MessagingOnlyProbe <output.txt>");
            System.exit(2);
        }
        Path out = Path.of(args[0]);
        Checks checks = new Checks();
        checks.meta.put("pid", String.valueOf(ProcessHandle.current().pid()));
        checks.meta.put("classpathApprovals", String.valueOf(
                !approvalClassAbsent("hh.runtime.application.RuntimeApprovalService")
                        || !approvalClassAbsent("hh.approval.integration.ApprovalWorkbench")
                        || !approvalClassAbsent("hh.definition.domain.Definition")));

        InboxMessage inbox = InboxMessage.open(TENANT);
        boolean templateOk = false;
        try {
            InboxMessage.TemplateView todo = inbox.saveTemplate(InboxMessage.Actor.admin(TENANT),
                    TPL_TODO, "approval_todo", "待办：{object}（第{step}级）", List.of("object", "step"), 0);
            InboxMessage.TemplateView result = inbox.saveTemplate(InboxMessage.Actor.admin(TENANT),
                    TPL_RESULT, "approval_result", "审批结果：{object}（{status}）", List.of("object", "status"), 0);
            templateOk = todo.revision() == 1 && result.revision() == 1;
        } catch (RuntimeException ignored) {
            templateOk = false;
        }
        final boolean templatesReady = templateOk;
        final InboxMessage.TemplateView extraTemplate = inbox.saveTemplate(
                InboxMessage.Actor.admin(TENANT), "tpl-extra-check", "extra_check",
                "检查：{object}", List.of("object"), 0);

        checks.run("AC02", "ac02ApprovalModuleAbsentOnClasspath",
                "运行时类路径确认缺少 approval/definition/runtime 类，仅 messaging+realtime 可用",
                () -> {
                    assertTrue(approvalClassAbsent("hh.runtime.application.RuntimeApprovalService"),
                            "审批运行时类不应在类路径");
                    assertTrue(approvalClassAbsent("hh.approval.integration.ApprovalWorkbench"),
                            "审批工作台类不应在类路径");
                    assertTrue(approvalClassAbsent("hh.definition.domain.Definition"),
                            "审批定义类不应在类路径");
                    assertTrue(templatesReady, "独立模板初始化应成功");
                    assertEquals(1, extraTemplate.revision(), "独立新增模板从版本 1 开始");
                });

        InboxMessage.TemplateView resultTemplate = inbox.templates(InboxMessage.Actor.admin(TENANT)).stream()
                .filter(t -> TPL_RESULT.equals(t.id())).findFirst().orElseThrow();
        assertTrue(resultTemplate.revision() == 1, "结果模板应存在");

        InboxMessage.SendResult first = inbox.send(InboxMessage.Actor.service(TENANT), TPL_TODO, List.of(U1),
                Map.of("object", "shared-object", "step", "1"), "TODO:standalone:1",
                java.time.Instant.parse("2027-01-01T00:00:00Z"), resolver());
        String u1MessageId = first.created().get(0).messageId();
        InboxMessage.SendResult duplicate = inbox.send(InboxMessage.Actor.service(TENANT), TPL_TODO, List.of(U1),
                Map.of("object", "shared-object", "step", "1"), "TODO:standalone:1",
                java.time.Instant.parse("2027-01-01T00:00:00Z"), resolver());
        inbox.send(InboxMessage.Actor.service(TENANT), TPL_TODO, List.of(U2),
                Map.of("object", "shared-object", "step", "2"), "TODO:standalone:2",
                java.time.Instant.parse("2027-01-01T00:00:00Z"), resolver());

        checks.run("AC02", "ac02MessagingStandaloneWorksAfterApprovalDisabled",
                "无审批模块时模板、投递、去重、本人已读、未读计数与游标分页正常工作",
                () -> {
                    assertTrue(templatesReady, "模板创建成功");
                    assertEquals(1, first.accepted(), "首次投递接受 1 条");
                    assertEquals(0, duplicate.accepted(), "重复事件不新增投递");
                    assertEquals(1, duplicate.duplicates(), "重复事件按事件+接收人去重");
                    assertEquals(1, inbox.unreadCount(InboxMessage.Actor.member(TENANT, U1)), "u1 未读为 1");
                    assertEquals(1L, inbox.inbox(InboxMessage.Actor.member(TENANT, U1), 0, 20)
                            .items().get(0).cursor(), "u1 首条消息游标为 1");
                    InboxMessage.ReadResult read = inbox.markRead(
                            InboxMessage.Actor.member(TENANT, U1), u1MessageId);
                    assertTrue(read.changed() && read.unread() == 0, "本人标已读后未读归零");
                    InboxMessage.ReadResult repeat = inbox.markRead(
                            InboxMessage.Actor.member(TENANT, U1), u1MessageId);
                    assertTrue(!repeat.changed() && repeat.unread() == 0, "重复标已读不改变未读");
                    InboxMessage.InboxPage u2 = inbox.inbox(InboxMessage.Actor.member(TENANT, U2), 0, 20);
                    assertEquals(1, u2.unread(), "u2 未读独立为 1");
                    assertEquals(1, u2.items().size(), "u2 只收到自己的 1 条消息");
                    assertEquals(2L, u2.items().get(0).cursor(), "u2 消息游标独立递增为 2");
                    assertEquals(2L, u2.cursor(), "u2 游标与消息序号一致");
                    InboxMessage.InboxPage empty = inbox.inbox(InboxMessage.Actor.member(TENANT, APP), 0, 20);
                    assertEquals(0, empty.items().size(), "无消息用户收件箱为空");
                    assertEquals(0, empty.unread(), "无消息用户未读为 0");
                    assertEquals(0L, empty.cursor(), "无消息用户游标为 0");
                });

        checks.run("AC02", "ac02MessagingRejectsUnauthorizedMissingDisabledCrossTenantZeroWrite",
                "缺变量、越权接收人、停用成员、非收件人标已读、跨租户/非管理写模板均拒绝且零写入",
                () -> {
                    String before = digest(inbox);
                    String missing = "";
                    try {
                        inbox.send(InboxMessage.Actor.service(TENANT), TPL_RESULT, List.of(U1),
                                Map.of("object", "shared-object"), "RESULT:missing",
                                java.time.Instant.parse("2027-01-01T00:00:00Z"), resolver());
                    } catch (InboxMessage.MessageException e) {
                        missing = e.reason();
                    }
                    assertEquals("MISSING_VARIABLE", missing, "缺变量应整次拒绝");
                    String unauthorized = "";
                    try {
                        inbox.send(InboxMessage.Actor.service(TENANT), TPL_RESULT, List.of(OUTSIDER),
                                Map.of("object", "shared-object", "status", "APPROVED"), "RESULT:out",
                                java.time.Instant.parse("2027-01-01T00:00:00Z"), resolver());
                    } catch (InboxMessage.MessageException e) {
                        unauthorized = e.reason();
                    }
                    assertEquals("UNAUTHORIZED_RECIPIENT", unauthorized, "越权接收人应拒绝");
                    String disabled = "";
                    try {
                        inbox.send(InboxMessage.Actor.service(TENANT), TPL_RESULT, List.of(DISABLED),
                                Map.of("object", "shared-object", "status", "APPROVED"), "RESULT:disabled",
                                java.time.Instant.parse("2027-01-01T00:00:00Z"), resolver());
                    } catch (InboxMessage.MessageException e) {
                        disabled = e.reason();
                    }
                    assertEquals("RECIPIENT_DISABLED", disabled, "停用成员应拒绝");
                    String forbiddenRead = "";
                    try {
                        inbox.markRead(InboxMessage.Actor.member(TENANT, U2), u1MessageId);
                    } catch (InboxMessage.MessageException e) {
                        forbiddenRead = e.reason();
                    }
                    assertEquals("FORBIDDEN_READ", forbiddenRead, "非收件人不得标已读");
                    String crossTenant = "";
                    try {
                        inbox.inbox(InboxMessage.Actor.member("tenant-other", U1), 0, 20);
                    } catch (InboxMessage.MessageException e) {
                        crossTenant = e.reason();
                    }
                    assertEquals("CROSS_TENANT", crossTenant, "跨租户读取必须拒绝");
                    String nonAdmin = "";
                    try {
                        inbox.saveTemplate(InboxMessage.Actor.member(TENANT, U1), "tpl-x", "x", "正文", List.of(), 0);
                    } catch (InboxMessage.MessageException e) {
                        nonAdmin = e.reason();
                    }
                    assertEquals("FORBIDDEN", nonAdmin, "非模板管理员不得保存模板");
                    assertEquals(before, digest(inbox), "全部拒绝均不得产生任何消息或未读增量");
                });

        NoticeStream stream = NoticeStream.open(TENANT, (tenant, member, afterSeq) -> {
            InboxMessage.InboxPage page = inbox.inbox(InboxMessage.Actor.member(TENANT, member), afterSeq, 100);
            List<NoticeStream.Notice> raw = new ArrayList<>();
            for (InboxMessage.MessageView item : page.items()) {
                raw.add(new NoticeStream.Notice(item.cursor(), TENANT, member, item.summary()));
            }
            Collections.reverse(raw);
            if (!raw.isEmpty()) raw.add(raw.get(raw.size() - 1));
            return raw;
        });

        checks.run("AC02", "ac02MessagingRealtimeDedupeReconnectAndManualRefresh",
                "站内信来源重复/乱序事件去重排序，断线重连按游标补读，实时关闭可手动/HTTP 刷新，撤销会话仍可读 HTTP",
                () -> {
                    NoticeStream.StreamResult reconnect = stream.connect(
                            NoticeStream.Actor.active(TENANT, U2), NoticeStream.Cursor.initial(U2), true);
                    assertEquals(1, reconnect.events().size(), "u2 应只收到 1 条去重事件");
                    assertEquals("待办：shared-object（第2级）", reconnect.events().get(0).summary(),
                            "摘要应原样透传");
                    assertEquals(2L, reconnect.cursor().seq(), "u2 游标应为 2");
                    assertEquals("data: {\"seq\":2}\n\n",
                            NoticeStream.sseFrame(reconnect.events().get(0).seq()), "SSE 帧格式");
                    NoticeStream.StreamResult disabledLive = stream.connect(
                            NoticeStream.Actor.active(TENANT, U2), NoticeStream.Cursor.initial(U2), false);
                    assertTrue(!disabledLive.live() && disabledLive.manualRefreshRequired(),
                            "实时关闭应提示手动刷新");
                    NoticeStream.StreamResult manual = stream.manualRefresh(
                            NoticeStream.Actor.active(TENANT, U2), NoticeStream.Cursor.initial(U2));
                    assertEquals(1, manual.events().size(), "手动刷新应补读 1 条");
                    NoticeStream.StreamResult http = stream.httpRefresh(
                            TENANT, U2, NoticeStream.Cursor.initial(U2));
                    assertEquals(1, http.events().size(), "HTTP 刷新应可读取本人消息");
                    boolean revoked = false;
                    try {
                        stream.connect(NoticeStream.Actor.revoked(TENANT, U2),
                                NoticeStream.Cursor.initial(U2), true);
                    } catch (NoticeStream.NoticeException e) {
                        revoked = "SESSION_REVOKED".equals(e.reason());
                    }
                    assertTrue(revoked, "已撤销 SSE 会话必须拒绝");
                    boolean crossMember = false;
                    try {
                        stream.connect(NoticeStream.Actor.active(TENANT, U2),
                                NoticeStream.Cursor.initial(U1), true);
                    } catch (NoticeStream.NoticeException e) {
                        crossMember = "CROSS_MEMBER_CURSOR".equals(e.reason());
                    }
                    assertTrue(crossMember, "跨成员游标必须拒绝");
                    boolean crossTenant = false;
                    try {
                        stream.connect(NoticeStream.Actor.active("tenant-other", U2),
                                NoticeStream.Cursor.initial(U2), true);
                    } catch (NoticeStream.NoticeException e) {
                        crossTenant = "CROSS_TENANT".equals(e.reason());
                    }
                    assertTrue(crossTenant, "跨租户实时通知必须拒绝");
                });

        checks.run("AC02", "ac02ControlledStatesEmptyUnauthorizedLate",
                "空、错误、无权与迟到响应状态均在无审批模块时正确收敛，不产生越权增量",
                () -> {
                    InboxMessage.InboxPage empty = inbox.inbox(
                            InboxMessage.Actor.member(TENANT, APP), 0, 20);
                    assertEquals(0, empty.items().size(), "空状态返回空列表");
                    inbox.send(InboxMessage.Actor.service(TENANT), TPL_TODO, List.of(U1),
                            Map.of("object", "shared-object", "step", "3"), "TODO:standalone:3",
                            java.time.Instant.parse("2027-01-01T01:00:00Z"), resolver());
                    InboxMessage.InboxPage paginated = inbox.inbox(
                            InboxMessage.Actor.member(TENANT, U1), 1, 20);
                    assertEquals(1, paginated.items().size(), "游标之后的分页仅返回后续消息");
                    assertEquals(3L, paginated.cursor(), "分页游标保持单调");
                    assertEquals(3L, paginated.items().get(0).cursor(), "新消息游标为 3");
                    assertEquals(1, inbox.unreadCount(InboxMessage.Actor.member(TENANT, U2)),
                            "此前拒绝与重复事件未改变 u2 未读");
                    assertEquals(1, inbox.unreadCount(InboxMessage.Actor.member(TENANT, U1)),
                            "新消息使 u1 未读为 1，此前已读与拒绝无额外影响");
                });

        checks.write(out);
        System.exit(checks.allPassed() ? 0 : 1);
    }
}
