package hh.messaging.domain;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * S07 之前的 BC-010 消息域交付：M02 模板版本、变量校验、接收人解析、投递去重、未读计数、
 * 游标分页与本人已读。
 *
 * <p>模板只追加版本，发布前校验正文占位符均已声明；发送前整批校验变量与接收人，
 * 任一缺变量、额外变量、越权接收人、停用成员或跨租户都整次拒绝且不产生未授权投递。
 * 同一事件与接收人通过 insertOnce 去重；仅收件人本人可读和标已读，重复已读未读计数不变。</p>
 */
public final class InboxMessage {
    private static final Pattern PLACEHOLDER = Pattern.compile("\\{([A-Za-z_][A-Za-z0-9_]*)}");
    private static final Pattern VARIABLE_NAME = Pattern.compile("[A-Za-z_][A-Za-z0-9_]*");

    /** 消息领域拒绝异常；reason 为稳定机器可读原因码。 */
    public static final class MessageException extends RuntimeException {
        private final String reason;

        public MessageException(String reason, String message) {
            super(message);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    /** 调用者身份：admin 管理模板，service/admin 可发送，member 仅读取本人收件箱。 */
    public record Actor(String tenantId, String role, String userId) {
        public static Actor admin(String tenantId) {
            return new Actor(tenantId, "admin", null);
        }

        public static Actor service(String tenantId) {
            return new Actor(tenantId, "service", null);
        }

        public static Actor member(String tenantId, String userId) {
            return new Actor(tenantId, "member", userId);
        }
    }

    /** 接收人解析结果：租户不匹配或不允许接收视为越权，active=false 为已停用成员。 */
    public record Recipient(String id, String tenantId, boolean active, boolean canReceive) {}

    /** 接收人解析协作端口；由目录/成员模块实现，领域层不直接读取其他域数据。 */
    public interface RecipientResolver {
        Recipient resolve(String tenantId, String recipientId);
    }

    /** 模板版本视图；variables 为声明变量，body 中的占位符必须全部在声明集合内。 */
    public record TemplateView(String id, String code, int revision, List<String> variables, String body) {
        public TemplateView {
            variables = List.copyOf(variables);
        }

        /**
         * 按声明变量严格渲染摘要：缺变量或调用方传入未声明变量都整次拒绝，
         * 不追加额外内容，避免替调用方扩大摘要。
         */
        public String render(Map<String, String> values) {
            if (values == null) throw new MessageException("MISSING_VARIABLE", "变量不能为空");
            Map<String, String> provided = values;
            for (String variable : variables) {
                String value = provided.get(variable);
                if (value == null || value.isBlank()) {
                    throw new MessageException("MISSING_VARIABLE", "缺少模板变量：" + variable);
                }
            }
            for (String key : provided.keySet()) {
                if (!variables.contains(key)) {
                    throw new MessageException("UNDECLARED_VARIABLE", "未声明变量：" + key);
                }
            }
            String rendered = body;
            for (String variable : variables) {
                rendered = rendered.replace("{" + variable + "}", provided.get(variable));
            }
            return rendered;
        }
    }

    /** 已读状态：仅本人可标已读；changed 表示本次是否真正改变未读计数。 */
    public record ReadState(boolean read, boolean changed) {}

    /** 收件箱消息视图；cursor 为单调递增序号，用于断线后按游标补读。 */
    public record MessageView(String messageId, long cursor, String tenantId, String recipientId,
                              String templateId, int templateVersion, String summary, String eventId,
                              Instant createdAt, boolean read) {
        public ReadState markRead(String recipient) {
            if (recipient == null || !recipient.equals(recipientId)) {
                throw new MessageException("FORBIDDEN_READ", "仅收件人本人可标已读");
            }
            return new ReadState(true, !read);
        }
    }

    /** 发送结果：accepted 为新投递数，duplicates 为按事件与接收人去重跳过的数量。 */
    public record SendResult(int accepted, int duplicates, List<MessageView> created) {
        public SendResult {
            created = List.copyOf(created);
        }
    }

    /** 收件箱分页：items 为去重后的本人消息，cursor 为下一次补读游标。 */
    public record InboxPage(List<MessageView> items, int unread, long cursor) {
        public InboxPage {
            items = List.copyOf(items);
        }
    }

    /** 已读命令结果：返回本人最新未读数与是否发生变化。 */
    public record ReadResult(String messageId, boolean read, int unread, boolean changed) {}

    private final String tenantId;
    private final Map<String, List<TemplateView>> templates = new LinkedHashMap<>();
    private final Map<String, MessageView> messagesById = new LinkedHashMap<>();
    private final Map<String, String> dedupeKeys = new LinkedHashMap<>();
    private long messageSeq = 0;

    private InboxMessage(String tenantId) {
        this.tenantId = tenantId;
    }

    /** 打开绑定租户的消息聚合。 */
    public static InboxMessage open(String tenantId) {
        if (tenantId == null || tenantId.isBlank()) throw new MessageException("INVALID_INPUT", "租户不能为空");
        return new InboxMessage(tenantId.trim());
    }

    public String tenantId() {
        return tenantId;
    }

    /** 查询最新模板列表；仅模板管理人员可读取。 */
    public List<TemplateView> templates(Actor actor) {
        requireTenant(actor);
        requireTemplateManager(actor);
        List<TemplateView> result = new ArrayList<>();
        for (List<TemplateView> versions : templates.values()) {
            if (!versions.isEmpty()) result.add(versions.get(versions.size() - 1));
        }
        return List.copyOf(result);
    }

    /**
     * 保存模板新版本：校验声明变量与正文占位符，未声明变量阻止发布；
     * expectedVersion 必须等于当前版本，旧版本覆盖或并发冲突拒绝。
     */
    public synchronized TemplateView saveTemplate(Actor actor, String templateId, String code, String body,
                                                   List<String> declaredVariables, long expectedVersion) {
        requireTenant(actor);
        requireTemplateManager(actor);
        if (isBlank(templateId) || isBlank(code) || isBlank(body)) {
            throw new MessageException("INVALID_INPUT", "模板编号、编码与正文不能为空");
        }
        List<String> variables = normalizeVariables(declaredVariables);
        Set<String> declared = new LinkedHashSet<>(variables);
        Matcher matcher = PLACEHOLDER.matcher(body);
        while (matcher.find()) {
            if (!declared.contains(matcher.group(1))) {
                throw new MessageException("UNDECLARED_VARIABLE", "正文占位符未声明：" + matcher.group(1));
            }
        }
        List<TemplateView> versions = templates.computeIfAbsent(templateId.trim(), key -> new ArrayList<>());
        int current = versions.isEmpty() ? 0 : versions.get(versions.size() - 1).revision();
        if (expectedVersion != current) throw new MessageException("VERSION_CONFLICT", "模板版本冲突");
        TemplateView next = new TemplateView(templateId.trim(), code.trim(), current + 1, variables, body);
        versions.add(next);
        return next;
    }

    /**
     * 按事件向接收人投递站内信：先整批校验变量与接收人，再按事件+接收人去重插入。
     * 任一变量或接收人非法时整次拒绝，不产生部分投递或内容泄露。
     */
    public synchronized SendResult send(Actor actor, String templateId, List<String> recipientIds,
                                        Map<String, String> variables, String eventId, Instant now,
                                        RecipientResolver resolver) {
        requireTenant(actor);
        if (!"admin".equals(actor.role()) && !"service".equals(actor.role())) {
            throw new MessageException("FORBIDDEN", "无消息发送权限");
        }
        if (isBlank(templateId) || isBlank(eventId) || now == null || resolver == null
                || recipientIds == null || recipientIds.isEmpty()) {
            throw new MessageException("INVALID_INPUT", "模板、接收人、事件与时间不能为空");
        }
        List<TemplateView> versions = templates.get(templateId.trim());
        if (versions == null || versions.isEmpty()) throw new MessageException("TEMPLATE_NOT_FOUND", "模板不存在");
        TemplateView template = versions.get(versions.size() - 1);
        String summary = template.render(variables);

        Set<String> uniqueRecipients = new LinkedHashSet<>();
        for (String recipientId : recipientIds) {
            if (isBlank(recipientId)) throw new MessageException("UNAUTHORIZED_RECIPIENT", "接收人不能为空");
            uniqueRecipients.add(recipientId.trim());
        }
        List<Recipient> resolved = new ArrayList<>();
        for (String recipientId : uniqueRecipients) {
            Recipient recipient = resolver.resolve(tenantId, recipientId);
            if (recipient == null || recipient.tenantId() == null || !tenantId.equals(recipient.tenantId())
                    || !recipient.canReceive()) {
                throw new MessageException("UNAUTHORIZED_RECIPIENT", "越权指定接收人：" + recipientId);
            }
            if (!recipient.active()) {
                throw new MessageException("RECIPIENT_DISABLED", "接收人已停用：" + recipientId);
            }
            resolved.add(recipient);
        }

        List<MessageView> created = new ArrayList<>();
        int duplicates = 0;
        for (Recipient recipient : resolved) {
            MessageView inserted = insertOnce(template, summary, eventId.trim(), recipient.id(), now);
            if (inserted == null) duplicates += 1;
            else created.add(inserted);
        }
        return new SendResult(created.size(), duplicates, created);
    }

    /** 按游标读取本人收件箱：返回去重后消息分页、未读数与下一次补读游标。 */
    public InboxPage inbox(Actor actor, long afterCursor, int limit) {
        requireTenant(actor);
        String userId = requireOwnUser(actor);
        if (afterCursor < 0) throw new MessageException("INVALID_CURSOR", "游标不能为负");
        if (limit < 1 || limit > 100) throw new MessageException("INVALID_LIMIT", "分页大小必须在 1 到 100 之间");
        List<MessageView> items = new ArrayList<>();
        long cursor = afterCursor;
        for (MessageView message : messagesById.values()) {
            if (!message.recipientId().equals(userId) || message.cursor() <= afterCursor) continue;
            if (items.size() >= limit) break;
            items.add(message);
            cursor = message.cursor();
        }
        return new InboxPage(items, unreadCount(actor), cursor);
    }

    /**
     * 标记本人消息已读：仅收件人本人可读，重复已读不改变未读计数与消息结果。
     */
    public synchronized ReadResult markRead(Actor actor, String messageId) {
        requireTenant(actor);
        String userId = requireOwnUser(actor);
        MessageView message = messagesById.get(messageId);
        if (message == null) throw new MessageException("MESSAGE_NOT_FOUND", "消息不存在");
        ReadState state = message.markRead(userId);
        if (!state.changed()) {
            return new ReadResult(messageId, true, unreadCount(actor), false);
        }
        MessageView updated = new MessageView(message.messageId(), message.cursor(), message.tenantId(),
                message.recipientId(), message.templateId(), message.templateVersion(), message.summary(),
                message.eventId(), message.createdAt(), true);
        messagesById.put(messageId, updated);
        return new ReadResult(messageId, true, unreadCount(actor), true);
    }

    /** 当前用户的未读消息数；不同接收人状态互不影响。 */
    public int unreadCount(Actor actor) {
        requireTenant(actor);
        String userId = requireOwnUser(actor);
        int count = 0;
        for (MessageView message : messagesById.values()) {
            if (message.recipientId().equals(userId) && !message.read()) count += 1;
        }
        return count;
    }

    /** 按事件与接收人去重插入：已存在返回 null，不重复创建也不重复累计未读。 */
    private MessageView insertOnce(TemplateView template, String summary, String eventId,
                                   String recipientId, Instant now) {
        String dedupeKey = eventId + "|" + recipientId;
        if (dedupeKeys.containsKey(dedupeKey)) return null;
        messageSeq += 1;
        String messageId = "msg-" + messageSeq;
        MessageView message = new MessageView(messageId, messageSeq, tenantId, recipientId,
                template.id(), template.revision(), summary, eventId, now, false);
        messagesById.put(messageId, message);
        dedupeKeys.put(dedupeKey, messageId);
        return message;
    }

    private static List<String> normalizeVariables(List<String> declaredVariables) {
        if (declaredVariables == null) return List.of();
        Set<String> unique = new LinkedHashSet<>();
        for (String raw : declaredVariables) {
            if (raw == null) throw new MessageException("INVALID_VARIABLE", "变量名不能为空");
            String name = raw.trim();
            if (!VARIABLE_NAME.matcher(name).matches()) {
                throw new MessageException("INVALID_VARIABLE", "变量名格式非法：" + raw);
            }
            unique.add(name);
        }
        return List.copyOf(unique);
    }

    private void requireTenant(Actor actor) {
        if (actor == null || isBlank(actor.tenantId())) throw new MessageException("FORBIDDEN", "缺少租户身份");
        if (!tenantId.equals(actor.tenantId())) throw new MessageException("CROSS_TENANT", "不能跨租户读取或投递消息");
    }

    private void requireTemplateManager(Actor actor) {
        if (!"admin".equals(actor.role())) throw new MessageException("FORBIDDEN", "无模板管理权限");
    }

    private static String requireOwnUser(Actor actor) {
        if (isBlank(actor.userId())) throw new MessageException("FORBIDDEN", "缺少本人身份");
        return actor.userId().trim();
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }
}
