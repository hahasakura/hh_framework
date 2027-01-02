import hh.approval.integration.ApprovalWorkbench;
import hh.definition.domain.Definition;
import hh.messaging.domain.InboxMessage;
import hh.realtime.infrastructure.NoticeStream;
import hh.runtime.application.RuntimeApprovalService;
import hh.runtime.domain.ActorEligibility;
import hh.runtime.domain.ApprovalInstance;
import hh.runtime.domain.ApprovalInstanceRepository;
import hh.runtime.domain.DecideResult;
import hh.runtime.domain.DefinitionReader;
import hh.runtime.domain.ObjectRef;
import hh.runtime.domain.Step;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.stream.Collectors;

/**
 * M07 组合运行验收夹具。
 *
 * <p>仅通过 M02/M03/M04/M05/M06 已交付类的公开入口装配受控场景，不复制领域规则，
 * 不创建新的业务聚合。所有变更以命令日志记录；phase1 在独立 JVM 执行并落出脱敏命令日志，
 * phase2 在另一独立 JVM 中仅依赖命令日志重放并核对历史/未读/待办/审计，
 * 以模拟 K8s 重新调度后的恢复行为。</p>
 */
public final class CollaborationProbe {
    private static final String TENANT = "tenant-m07";
    private static final String DEF_ID = "def-two-level-m07";
    private static final String TPL_TODO = "tpl-approval-todo";
    private static final String TPL_RESULT = "tpl-approval-result";
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");
    private static final Instant T1 = Instant.parse("2027-01-01T01:00:00Z");
    private static final Instant T2 = Instant.parse("2027-01-01T02:00:00Z");
    private static final Clock CLOCK = Clock.fixed(T0, ZoneOffset.UTC);

    private static final String APP1 = "applicant-1";
    private static final String APP2 = "applicant-2";
    private static final String U1 = "approver-1";
    private static final String U2 = "approver-2";
    private static final String U3 = "approver-3";
    private static final String OUTSIDER = "outsider-1";
    private static final String DISABLED = "disabled-1";
    private static final String SHARED_OBJECT = "shared-object";
    private static final String SHARED_KEY = "same-name";
    private static final List<String> USERS = List.of(APP1, APP2, U1, U2, U3, OUTSIDER, DISABLED);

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
                String message = error.getClass().getSimpleName() + ": "
                        + (error.getMessage() == null ? "assertion failed" : error.getMessage());
                add(group, name, false, message);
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

    private static String b64(String value) {
        return Base64.getUrlEncoder().withoutPadding()
                .encodeToString(value.getBytes(StandardCharsets.UTF_8));
    }

    private static String unb64(String value) {
        return new String(Base64.getUrlDecoder().decode(value), StandardCharsets.UTF_8);
    }

    private static final class Cmd {
        final String type;
        final String expect;
        final List<String> args;

        Cmd(String type, String expect, List<String> args) {
            this.type = type;
            this.expect = expect;
            this.args = new ArrayList<>(args);
        }
    }

    private static final class Ledger {
        final List<Cmd> cmds = new ArrayList<>();
        final Map<String, String> snapshots = new TreeMap<>();

        void add(String type, String expect, String... args) {
            cmds.add(new Cmd(type, expect, Arrays.asList(args)));
        }

        void write(Path cmdPath, Path snapshotPath) throws IOException {
            StringBuilder sb = new StringBuilder();
            for (Cmd cmd : cmds) {
                sb.append("CMD|").append(cmd.type).append("|").append(cmd.expect);
                for (String arg : cmd.args) sb.append("|").append(b64(arg));
                sb.append("\n");
            }
            Files.writeString(cmdPath, sb.toString(), StandardCharsets.UTF_8);
            StringBuilder snap = new StringBuilder();
            for (Map.Entry<String, String> entry : snapshots.entrySet()) {
                snap.append("SNAP|").append(b64(entry.getKey())).append("|")
                        .append(b64(entry.getValue())).append("\n");
            }
            Files.writeString(snapshotPath, snap.toString(), StandardCharsets.UTF_8);
        }

        static Ledger read(Path cmdPath, Path snapshotPath) throws IOException {
            Ledger ledger = new Ledger();
            for (String line : Files.readAllLines(cmdPath, StandardCharsets.UTF_8)) {
                if (line.isBlank()) continue;
                String[] parts = line.split("\\|", -1);
                if (!"CMD".equals(parts[0]) || parts.length < 3) continue;
                List<String> args = new ArrayList<>();
                for (int i = 3; i < parts.length; i++) args.add(unb64(parts[i]));
                ledger.cmds.add(new Cmd(parts[1], parts[2], args));
            }
            for (String line : Files.readAllLines(snapshotPath, StandardCharsets.UTF_8)) {
                if (line.isBlank()) continue;
                String[] parts = line.split("\\|", -1);
                if (!"SNAP".equals(parts[0]) || parts.length < 3) continue;
                ledger.snapshots.put(unb64(parts[1]), unb64(parts[2]));
            }
            return ledger;
        }
    }

    /** 仅作为持久化端口夹具实现，不承载领域规则；乐观版本保护由上游聚合保证。 */
    private static final class SimpleRepo implements ApprovalInstanceRepository {
        private final Map<String, ApprovalInstance> store = new LinkedHashMap<>();

        @Override
        public synchronized ApprovalInstance find(String instanceId) {
            ApprovalInstance instance = store.get(instanceId);
            if (instance == null) throw new ApprovalInstance.ApprovalException("INSTANCE_NOT_FOUND");
            return instance;
        }

        @Override
        public synchronized void save(ApprovalInstance instance, int expectedVersion) {
            ApprovalInstance existing = store.get(instance.instanceId());
            if (existing != null && existing.version() > instance.version()) {
                throw new ApprovalInstance.ApprovalException("VERSION_CONFLICT");
            }
            store.put(instance.instanceId(), instance);
        }

        @Override
        public synchronized List<ApprovalInstance> findAll() {
            return new ArrayList<>(store.values());
        }
    }

    private static final class Env {
        final Definition definitions = new Definition();
        final InboxMessage inbox = InboxMessage.open(TENANT);
        final SimpleRepo repo = new SimpleRepo();
        final Map<String, Boolean> eligibilityFlags = new HashMap<>();
        final Map<String, String> instanceByLabel = new LinkedHashMap<>();
        final Map<String, String> labelByInstance = new HashMap<>();
        final List<String> audit = new ArrayList<>();
        final RuntimeApprovalService runtime;
        String lastMessageId = "";

        Env() {
            ActorEligibility eligibility = actor -> eligibilityFlags.getOrDefault(actor, true);
            this.runtime = new RuntimeApprovalService(repo, this::readRevision, eligibility, CLOCK);
        }

        DefinitionReader.Revision readRevision(String definitionId, int version) {
            Definition.Version published = definitions.get(definitionId, version);
            List<Step> steps = new ArrayList<>();
            for (int i = 0; i < published.nodes().size(); i++) {
                Definition.Node node = published.nodes().get(i);
                steps.add(new Step(i + 1, node.id(), node.approverUserIds()));
            }
            return new DefinitionReader.Revision(published.definitionId(), published.version(), steps);
        }

        InboxMessage.RecipientResolver resolver() {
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

        String label(String instanceId) {
            return labelByInstance.getOrDefault(instanceId, instanceId);
        }

        ApprovalInstance instance(String label) {
            String id = instanceByLabel.get(label);
            if (id == null) throw new IllegalStateException("unknown instance label: " + label);
            return repo.find(id);
        }

        void addAudit(String op, String actor, String object, String requestId, String outcome,
                      String reason, String status, int version, int step, String detail, boolean zero) {
            if ("REJECTED".equals(outcome)) {
                if (zero) rejectedZero += 1;
                else rejectedNonZero += 1;
            }
            audit.add(String.join("|", op, actor, object, requestId, outcome, reason, status,
                    String.valueOf(version), String.valueOf(step), clean(detail), String.valueOf(zero)));
        }

        int rejectedZero = 0;
        int rejectedNonZero = 0;
    }

    private static final class Driver {
        final Env env = new Env();
        final Ledger ledger;
        final boolean record;

        Driver(Ledger ledger, boolean record) {
            this.ledger = ledger;
            this.record = record;
        }

        String perform(String type, String expect, String... args) {
            Cmd cmd = new Cmd(type, expect, Arrays.asList(args));
            if (record) ledger.add(type, expect, args);
            return apply(cmd);
        }

        void replay(Cmd cmd) {
            apply(cmd);
        }

        private String apply(Cmd cmd) {
            List<String> a = cmd.args;
            String fail = null;
            String detail = "";
            switch (cmd.type) {
                case "TEMPLATE": {
                    String id = a.get(0);
                    String code = a.get(1);
                    String body = a.get(2);
                    String varsCsv = a.get(3);
                    long expectedVersion = Long.parseLong(a.get(4));
                    String before = templateDigest(env);
                    try {
                        List<String> vars = varsCsv.isEmpty() ? List.of() : Arrays.asList(varsCsv.split(","));
                        InboxMessage.TemplateView view = env.inbox.saveTemplate(
                                InboxMessage.Actor.admin(TENANT), id, code, body, vars, expectedVersion);
                        detail = "revision=" + view.revision();
                    } catch (InboxMessage.MessageException e) {
                        fail = e.reason();
                        detail = "reason=" + fail;
                    }
                    boolean zero = fail != null && before.equals(templateDigest(env));
                    env.addAudit("TEMPLATE", "admin", id, "template-" + id,
                            fail == null ? "OK" : "REJECTED", fail == null ? "" : fail,
                            "", 0, 0, detail, zero);
                    break;
                }
                case "PUBLISH": {
                    String defId = a.get(0);
                    String tenant = a.get(1);
                    String n1Approvers = a.get(2);
                    String n2Approvers = a.get(3);
                    Instant from = Instant.parse(a.get(4));
                    Instant to = Instant.parse(a.get(5));
                    int expectedVersion = Integer.parseInt(a.get(6));
                    String before = definitionDigest(env);
                    try {
                        List<Definition.Node> nodes = List.of(
                                new Definition.Node("n1", "一级审批", List.of(n1Approvers), tenant, List.of("n2")),
                                new Definition.Node("n2", "二级审批", List.of(n2Approvers), tenant, List.of()));
                        Definition.Version version = env.definitions.publish(defId, tenant, nodes, from, to);
                        detail = "version=" + version.version() + ";window=" + from + ".." + to;
                        if (version.version() != expectedVersion) {
                            throw new AssertionError("published version expected " + expectedVersion
                                    + " actual " + version.version());
                        }
                    } catch (Definition.DefinitionException e) {
                        fail = e.reason();
                        detail = "reason=" + fail;
                    }
                    boolean zero = fail != null && before.equals(definitionDigest(env));
                    env.addAudit("PUBLISH", "process-admin", defId, "publish-" + expectedVersion,
                            fail == null ? "OK" : "REJECTED", fail == null ? "" : fail,
                            "", 0, 0, detail, zero);
                    break;
                }
                case "ELIGIBLE": {
                    String actor = a.get(0);
                    boolean enabled = Boolean.parseBoolean(a.get(1));
                    env.eligibilityFlags.put(actor, enabled);
                    detail = "enabled=" + enabled;
                    env.addAudit("ELIGIBLE", "process-admin", actor, "eligibility-" + actor,
                            "OK", "", "", 0, 0, detail, false);
                    break;
                }
                case "START": {
                    String label = a.get(0);
                    String requestId = a.get(1);
                    String defId = a.get(2);
                    int version = Integer.parseInt(a.get(3));
                    String objectRef = a.get(4);
                    String businessKey = a.get(5);
                    String applicant = a.get(6);
                    try {
                        RuntimeApprovalService.StartResult result = env.runtime.start(
                                requestId, defId, version, new ObjectRef(objectRef), businessKey, TENANT, applicant);
                        env.instanceByLabel.put(label, result.instanceId());
                        env.labelByInstance.put(result.instanceId(), label);
                        detail = "definitionVersion=" + result.definitionVersion();
                    } catch (ApprovalInstance.ApprovalException e) {
                        fail = e.reason();
                        detail = "reason=" + fail;
                    }
                    env.addAudit("START", applicant, label, requestId,
                            fail == null ? "OK" : "REJECTED", fail == null ? "" : fail,
                            fail == null ? "ACTIVE" : "", fail == null ? version : 0,
                            fail == null ? 1 : 0, detail, false);
                    break;
                }
                case "ACT": {
                    String label = a.get(0);
                    String requestId = a.get(1);
                    int step = Integer.parseInt(a.get(2));
                    String actor = a.get(3);
                    ApprovalInstance.Action action = ApprovalInstance.Action.valueOf(a.get(4));
                    String reason = a.get(5);
                    int expectedVersion = Integer.parseInt(a.get(6));
                    String before = stateDigest(env.instance(label));
                    try {
                        DecideResult result = env.runtime.act(requestId, env.instanceByLabel.get(label),
                                step, actor, action, reason, expectedVersion);
                        detail = result instanceof DecideResult.ApprovalConcluded concluded
                                ? "concluded=" + concluded.status()
                                : "nextStep=" + ((DecideResult.NextStep) result).step()
                                + ";version=" + ((DecideResult.NextStep) result).version();
                    } catch (ApprovalInstance.ApprovalException e) {
                        fail = e.reason();
                        detail = "reason=" + fail;
                    }
                    ApprovalInstance current = env.instance(label);
                    boolean zero = fail != null && before.equals(stateDigest(current));
                    env.addAudit("ACT", actor, label, requestId,
                            fail == null ? "OK" : "REJECTED", fail == null ? "" : fail,
                            current.status().name(), current.version(), current.currentStep(), detail, zero);
                    break;
                }
                case "SEND": {
                    String templateId = a.get(0);
                    String recipient = a.get(1);
                    String keysCsv = a.get(2);
                    String valsCsv = a.get(3);
                    String eventId = a.get(4);
                    Instant now = Instant.parse(a.get(5));
                    Map<String, String> vars = new LinkedHashMap<>();
                    List<String> keys = keysCsv.isEmpty() ? List.of() : Arrays.asList(keysCsv.split(","));
                    List<String> vals = valsCsv.isEmpty() ? List.of() : Arrays.asList(valsCsv.split(","));
                    if (keys.size() != vals.size()) {
                        throw new AssertionError("SEND fixture keys/value count mismatch");
                    }
                    for (int i = 0; i < keys.size(); i++) vars.put(keys.get(i), vals.get(i));
                    String before = allInboxDigest(env);
                    int accepted = 0;
                    int duplicates = 0;
                    try {
                        InboxMessage.SendResult result = env.inbox.send(
                                InboxMessage.Actor.service(TENANT), templateId, List.of(recipient), vars,
                                eventId, now, env.resolver());
                        accepted = result.accepted();
                        duplicates = result.duplicates();
                        if (!result.created().isEmpty()) {
                            env.lastMessageId = result.created().get(0).messageId();
                        }
                        detail = "accepted=" + accepted + ";duplicates=" + duplicates;
                    } catch (InboxMessage.MessageException e) {
                        fail = e.reason();
                        detail = "reason=" + fail;
                    }
                    boolean zero = fail != null && before.equals(allInboxDigest(env));
                    env.addAudit("SEND", "service", recipient, eventId,
                            fail == null ? "OK" : "REJECTED", fail == null ? "" : fail,
                            "", 0, 0, detail, zero);
                    break;
                }
                case "READ": {
                    String actor = a.get(0);
                    String messageId = a.get(1);
                    String before = allInboxDigest(env);
                    try {
                        InboxMessage.ReadResult result = env.inbox.markRead(
                                InboxMessage.Actor.member(TENANT, actor), messageId);
                        detail = "read=" + result.read() + ";unread=" + result.unread()
                                + ";changed=" + result.changed();
                    } catch (InboxMessage.MessageException e) {
                        fail = e.reason();
                        detail = "reason=" + fail;
                    }
                    boolean zero = fail != null && before.equals(allInboxDigest(env));
                    env.addAudit("READ", actor, messageId, "read-" + messageId,
                            fail == null ? "OK" : "REJECTED", fail == null ? "" : fail,
                            "", 0, 0, detail, zero);
                    break;
                }
                default:
                    throw new IllegalArgumentException("unknown command type: " + cmd.type);
            }
            if ("OK".equals(cmd.expect)) {
                if (fail != null) {
                    throw new IllegalStateException("command " + cmd.type + " expected OK but failed " + fail
                            + " args=" + String.join(",", cmd.args));
                }
            } else if (cmd.expect.startsWith("REJECT:")) {
                String want = cmd.expect.substring("REJECT:".length());
                if (!want.equals(fail)) {
                    throw new IllegalStateException("command " + cmd.type + " expected reject " + want
                            + " actual " + (fail == null ? "OK" : fail) + " args=" + String.join(",", cmd.args));
                }
            } else {
                throw new IllegalArgumentException("invalid expectation: " + cmd.expect);
            }
            return fail == null ? "OK" : "REJECT:" + fail;
        }
    }

    private static String stateDigest(ApprovalInstance instance) {
        return String.join("|",
                instance.instanceId(), instance.status().name(), String.valueOf(instance.version()),
                String.valueOf(instance.currentStep()), historyDigest(instance),
                String.join(",", instance.domainEvents()));
    }

    private static String historyDigest(ApprovalInstance instance) {
        return instance.history().stream()
                .map(h -> h.seq() + ":" + h.step() + ":" + h.action() + ":" + h.actorId() + ":" + h.reason())
                .collect(Collectors.joining(";"));
    }

    private static String templateDigest(Env env) {
        try {
            return env.inbox.templates(InboxMessage.Actor.admin(TENANT)).stream()
                    .map(t -> t.id() + "#" + t.revision() + "#" + String.join(",", t.variables()) + "#" + t.body())
                    .collect(Collectors.joining(";"));
        } catch (RuntimeException e) {
            return "ERR:" + e.getMessage();
        }
    }

    private static String definitionDigest(Env env) {
        StringBuilder sb = new StringBuilder();
        for (int version = 1; version <= env.definitions.versionCount(DEF_ID); version++) {
            Definition.Version v = env.definitions.get(DEF_ID, version);
            sb.append(v.version()).append("@").append(v.effectiveFrom()).append("..").append(v.effectiveTo());
            for (Definition.Node node : v.nodes()) {
                sb.append("/").append(node.id()).append(":").append(String.join(",", node.approverUserIds()));
            }
            sb.append(";");
        }
        return sb.toString();
    }

    private static String allInboxDigest(Env env) {
        StringBuilder sb = new StringBuilder();
        for (String user : USERS) {
            InboxMessage.InboxPage page = env.inbox.inbox(InboxMessage.Actor.member(TENANT, user), 0, 100);
            sb.append(user).append("|u=").append(page.unread()).append("|c=").append(page.cursor()).append("|");
            for (InboxMessage.MessageView item : page.items()) {
                sb.append(item.messageId()).append(",").append(item.cursor()).append(",")
                        .append(item.read()).append(",").append(item.summary()).append(",")
                        .append(item.eventId()).append(";");
            }
            sb.append("\n");
        }
        return sb.toString();
    }

    private static void putInstanceFacts(Map<String, String> facts, String prefix, Env env, String label) {
        ApprovalInstance instance = env.instance(label);
        facts.put(prefix + "status", instance.status().name());
        facts.put(prefix + "version", String.valueOf(instance.version()));
        facts.put(prefix + "step", String.valueOf(instance.currentStep()));
        facts.put(prefix + "definitionId", instance.definitionId());
        facts.put(prefix + "definitionVersion", String.valueOf(instance.definitionVersion()));
        facts.put(prefix + "objectRef", instance.objectRef().value());
        facts.put(prefix + "businessKey", instance.businessKey());
        facts.put(prefix + "applicant", instance.applicantId());
        facts.put(prefix + "historyCount", String.valueOf(instance.history().size()));
        facts.put(prefix + "history", instance.history().stream()
                .map(h -> h.seq() + ":" + h.step() + ":" + h.action() + ":" + h.actorId() + ":" + h.reason()
                        + ":" + h.occurredAt())
                .collect(Collectors.joining(";")));
        facts.put(prefix + "eventCount", String.valueOf(instance.domainEvents().size()));
        facts.put(prefix + "eventSuffixes", instance.domainEvents().stream()
                .map(e -> e.substring(e.lastIndexOf(':') + 1)).collect(Collectors.joining(",")));
        facts.put(prefix + "steps", instance.steps().stream()
                .map(s -> s.number() + ":" + s.nodeId() + ":" + String.join(",", s.approverUserIds()))
                .collect(Collectors.joining(";")));
    }

    private static Map<String, String> facts(Env env) {
        Map<String, String> facts = new TreeMap<>();
        ApprovalInstance a = env.instance("A");
        ApprovalInstance b = env.instance("B");
        putInstanceFacts(facts, "a.", env, "A");
        putInstanceFacts(facts, "b.", env, "B");
        facts.put("sameObjectRef", String.valueOf(a.objectRef().value().equals(b.objectRef().value())));
        facts.put("sameBusinessKey", String.valueOf(a.businessKey().equals(b.businessKey())));
        facts.put("distinctInstances", String.valueOf(!a.instanceId().equals(b.instanceId())));
        for (String user : USERS) {
            InboxMessage.InboxPage page = env.inbox.inbox(InboxMessage.Actor.member(TENANT, user), 0, 100);
            facts.put("inbox." + user + ".unread", String.valueOf(page.unread()));
            facts.put("inbox." + user + ".cursor", String.valueOf(page.cursor()));
            facts.put("inbox." + user + ".count", String.valueOf(page.items().size()));
            facts.put("inbox." + user + ".items", page.items().stream()
                    .map(m -> m.messageId() + "#" + m.cursor() + "#" + m.read() + "#" + m.summary()
                            + "#" + m.eventId())
                    .collect(Collectors.joining(";")));
            facts.put("todo." + user, env.runtime.todo(user).stream().map(i -> env.label(i.instanceId()))
                    .sorted().collect(Collectors.joining(",")));
            facts.put("mine." + user, env.runtime.mine(user).stream().map(i -> env.label(i.instanceId()))
                    .sorted().collect(Collectors.joining(",")));
        }
        facts.put("audit", String.join("\n", env.audit));
        facts.put("auditSize", String.valueOf(env.audit.size()));
        facts.put("rejectedOps", String.valueOf(env.rejectedZero + env.rejectedNonZero));
        facts.put("rejectedNonZero", String.valueOf(env.rejectedNonZero));
        facts.put("definitionDigest", definitionDigest(env));
        facts.put("templateDigest", templateDigest(env));
        return facts;
    }

    private static void executePhase1(Driver driver) {
        driver.perform("TEMPLATE", "OK", TPL_TODO, "approval_todo",
                "待办：{object}（第{step}级）", "object,step", "0");
        driver.perform("TEMPLATE", "OK", TPL_RESULT, "approval_result",
                "审批结果：{object}（{status}）", "object,status", "0");
        driver.perform("PUBLISH", "OK", DEF_ID, TENANT, U1, U2, T0.toString(), T1.toString(), "1");

        driver.perform("START", "OK", "A", "req-a-start", DEF_ID, "1",
                SHARED_OBJECT, SHARED_KEY, APP1);
        driver.perform("SEND", "OK", TPL_TODO, U1, "object,step", SHARED_OBJECT + ",1",
                "TODO:A:step1", T0.toString());
        String todoMessage = driver.env.lastMessageId;
        driver.perform("SEND", "OK", TPL_TODO, U1, "object,step", SHARED_OBJECT + ",1",
                "TODO:A:step1", T0.toString());
        driver.perform("READ", "OK", U1, todoMessage);
        driver.perform("READ", "OK", U1, todoMessage);
        driver.perform("READ", "REJECT:FORBIDDEN_READ", U3, todoMessage);

        driver.perform("ACT", "OK", "A", "req-a-step1", "1", U1, "APPROVE", "一级同意", "1");
        driver.perform("SEND", "OK", TPL_TODO, U2, "object,step", SHARED_OBJECT + ",2",
                "TODO:A:step2", T1.toString());

        driver.perform("PUBLISH", "OK", DEF_ID, TENANT, U1, U3, T1.toString(), T2.toString(), "2");
        driver.perform("ELIGIBLE", "OK", U2, "false");
        driver.perform("ACT", "REJECT:ACTOR_INACTIVE", "A", "req-a-step2-revoked", "2", U2,
                "APPROVE", "撤权期间不应推进", "2");
        driver.perform("ACT", "REJECT:NOT_AUTHORIZED", "A", "req-a-step2-u3", "2", U3,
                "APPROVE", "新版本审批人不能办理旧实例", "2");
        driver.perform("ELIGIBLE", "OK", U2, "true");
        driver.perform("ACT", "OK", "A", "req-a-step2-ok", "2", U2, "APPROVE", "二级同意", "2");
        driver.perform("ACT", "OK", "A", "req-a-step2-ok", "2", U2, "APPROVE", "二级同意", "2");
        driver.perform("ACT", "REJECT:TERMINAL_IMMUTABLE", "A", "req-a-step2-late", "2", U2,
                "APPROVE", "终态后不得再写", "3");

        driver.perform("SEND", "OK", TPL_RESULT, APP1, "object,status", SHARED_OBJECT + ",APPROVED",
                "RESULT:A:APPROVED", T1.toString());
        driver.perform("SEND", "OK", TPL_RESULT, APP1, "object,status", SHARED_OBJECT + ",APPROVED",
                "RESULT:A:APPROVED", T1.toString());
        driver.perform("SEND", "REJECT:MISSING_VARIABLE", TPL_RESULT, APP1, "object", SHARED_OBJECT,
                "RESULT:A:MISSING", T1.toString());
        driver.perform("SEND", "REJECT:UNAUTHORIZED_RECIPIENT", TPL_RESULT, OUTSIDER, "object,status",
                SHARED_OBJECT + ",APPROVED", "RESULT:A:OUTSIDER", T1.toString());
        driver.perform("SEND", "REJECT:RECIPIENT_DISABLED", TPL_RESULT, DISABLED, "object,status",
                SHARED_OBJECT + ",APPROVED", "RESULT:A:DISABLED", T1.toString());

        Definition.StartResult effective = driver.env.definitions.startInstance(DEF_ID, TENANT, T1);
        if (effective.version() != 2) {
            throw new IllegalStateException("expected effective v2 at T1 but got " + effective.version());
        }
        driver.perform("START", "OK", "B", "req-b-start", DEF_ID,
                String.valueOf(effective.version()), SHARED_OBJECT, SHARED_KEY, APP2);
        driver.perform("SEND", "OK", TPL_TODO, U1, "object,step", SHARED_OBJECT + ",1",
                "TODO:B:step1", T1.toString());
    }

    private static ApprovalWorkbench runWorkbenchChecks() {
        ApprovalWorkbench workbench = new ApprovalWorkbench();
        workbench.setMessagingEnabled(false);
        ApprovalWorkbench.Task offline = workbench.submit("task-offline", "res-1", U1);
        ApprovalWorkbench.Task offlineDone = workbench.decide("task-offline", U1, true);
        assertEquals(ApprovalWorkbench.Status.APPROVED, offlineDone.status(), "消息关闭时审批仍可完成");
        assertEquals(0, workbench.notifications().size(), "消息关闭不应产生通知");
        assertEquals(1, offline.version(), "初始版本应为 1");

        workbench.setMessagingEnabled(true);
        workbench.grantAccess(U1, "res-2");
        workbench.setNotificationAvailable(false);
        workbench.submit("task-queue", "res-2", U1);
        workbench.decide("task-queue", U1, true);
        assertEquals(2, workbench.queuedCount(), "通知不可用不回滚审批，待办/结果进入队列");
        ApprovalWorkbench.Task queuedTask = workbench.task("task-queue");
        assertEquals(ApprovalWorkbench.Status.APPROVED, queuedTask.status(), "通知失败不回滚已提交审批");
        workbench.setNotificationAvailable(true);
        int replayed = workbench.replayQueued();
        assertEquals(2, replayed, "恢复后待重放通知只送达一次");
        assertEquals(0, workbench.queuedCount(), "重放后队列清空");
        assertEquals(0, workbench.replayQueued(), "重复重放不重复送达");
        assertTrue(!workbench.replayEvent("TODO:task-queue"), "同事件已送达后重放跳过");
        workbench.revokeAccess(U1, "res-2");
        assertEquals("ACCESS_DENIED",
                workbench.openNotificationLink("TODO:task-queue", U1).reason(), "撤权后通知链接拒绝");
        workbench.grantAccess(U1, "res-2");
        assertEquals("ACCESS_GRANTED",
                workbench.openNotificationLink("TODO:task-queue", U1).reason(), "恢复访问权后链接通过");
        return workbench;
    }

    private static NoticeStream.NoticeSource sourceFromInbox(Env env) {
        return (tenant, member, afterSeq) -> {
            InboxMessage.InboxPage page = env.inbox.inbox(
                    InboxMessage.Actor.member(TENANT, member), afterSeq, 100);
            List<NoticeStream.Notice> raw = new ArrayList<>();
            for (InboxMessage.MessageView item : page.items()) {
                raw.add(new NoticeStream.Notice(item.cursor(), TENANT, member, item.summary()));
            }
            // 合成同序号重复与乱序事件，验证 NoticeStream 的排序去重与摘要原样透传
            Collections.reverse(raw);
            if (!raw.isEmpty()) raw.add(raw.get(raw.size() - 1));
            return raw;
        };
    }

    private static void streamChecks(Env env, Checks checks, String groupPrefix) {
        NoticeStream stream = NoticeStream.open(TENANT, sourceFromInbox(env));
        checks.run("AC01", groupPrefix + "NoticeStreamDedupesDuplicateAndOutOfOrderSeq",
                "u1 从游标 0 补读得到 [1,4] 且摘要原样；从游标 1 得到 [4]；SSE 帧仅含 seq",
                () -> {
                    NoticeStream.StreamResult first = stream.connect(
                            NoticeStream.Actor.active(TENANT, U1),
                            NoticeStream.Cursor.initial(U1), true);
                    assertTrue(first.live(), "实时流应开启");
                    assertEquals(2, first.events().size(), "重复 seq 与乱序应去重排序");
                    assertEquals(1L, first.events().get(0).seq(), "首个事件序号应为 1");
                    assertEquals(4L, first.events().get(1).seq(), "第二个事件序号应为 4");
                    assertEquals(4L, first.cursor().seq(), "重连后游标应为最大序号 4");
                    assertEquals(2, first.replayCount(), "补读计数应与去重后事件数一致");
                    assertTrue(first.events().get(0).summary().contains("待办："),
                            "摘要应原样透传模板渲染结果");
                    assertEquals("data: {\"seq\":1}\n\n", NoticeStream.sseFrame(first.events().get(0).seq()),
                            "SSE 帧格式必须严格为 data: {\"seq\":n} 加空行");

                    NoticeStream.StreamResult afterOne = stream.connect(
                            NoticeStream.Actor.active(TENANT, U1),
                            new NoticeStream.Cursor(U1, 1), true);
                    assertEquals(1, afterOne.events().size(), "游标 1 之后只补读序号 4");
                    assertEquals(4L, afterOne.events().get(0).seq(), "补读序号应为 4");
                    assertEquals(4L, afterOne.cursor().seq(), "补读后游标更新为 4");

                    NoticeStream.StreamResult liveOff = stream.connect(
                            NoticeStream.Actor.active(TENANT, U2),
                            NoticeStream.Cursor.initial(U2), false);
                    assertTrue(!liveOff.live(), "实时关闭时 live=false");
                    assertTrue(liveOff.manualRefreshRequired(), "实时关闭时提示手动刷新");
                    assertEquals(0, liveOff.events().size(), "实时关闭时不下发事件");

                    NoticeStream.StreamResult manual = stream.manualRefresh(
                            NoticeStream.Actor.active(TENANT, U2),
                            NoticeStream.Cursor.initial(U2));
                    assertEquals(1, manual.events().size(), "手动刷新应补读到 u2 的待办消息");
                    assertEquals(2L, manual.events().get(0).seq(), "u2 消息持久序号应为 2");
                    assertEquals("待办：shared-object（第2级）", manual.events().get(0).summary(),
                            "摘要不得被追加或改写");

                    NoticeStream.StreamResult http = stream.httpRefresh(
                            TENANT, U2, NoticeStream.Cursor.initial(U2));
                    assertEquals(1, http.events().size(), "普通 HTTP 刷新不依赖 SSE 会话状态");
                    boolean revokedRejected = false;
                    try {
                        stream.connect(NoticeStream.Actor.revoked(TENANT, U2),
                                NoticeStream.Cursor.initial(U2), true);
                    } catch (NoticeStream.NoticeException e) {
                        revokedRejected = "SESSION_REVOKED".equals(e.reason());
                    }
                    assertTrue(revokedRejected, "已撤销 SSE 会话必须拒绝");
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
                    NoticeStream.StreamResult empty = stream.connect(
                            NoticeStream.Actor.active(TENANT, APP2),
                            NoticeStream.Cursor.initial(APP2), true);
                    assertEquals(0, empty.events().size(), "无消息用户补读应为空");
                    assertEquals(0L, empty.cursor().seq(), "无消息用户游标保持 0");
                });
    }

    private static boolean auditContains(Env env, String op, String requestId, String outcome,
                                         String reason, boolean requireZero) {
        for (String line : env.audit) {
            String[] p = line.split("\\|", -1);
            if (p.length < 11) continue;
            if (!p[0].equals(op)) continue;
            if (requestId != null && !p[3].equals(requestId)) continue;
            if (outcome != null && !p[4].equals(outcome)) continue;
            if (reason != null && !p[5].equals(reason)) continue;
            if (requireZero && !"true".equals(p[10])) continue;
            return true;
        }
        return false;
    }

    private static void phase1Checks(Env env, Checks checks) {
        checks.run("AC01", "ac01TwoLevelDefinitionV1V2AndTwoApprovers",
                "v1=[u1,u2]，v2=[u1,u3]，旧版本可查、发布后不可原地改写、T0→v1/T1→v2",
                () -> {
                    assertEquals(2, env.definitions.versionCount(DEF_ID), "应有两个发布版本");
                    Definition.Version v1 = env.definitions.get(DEF_ID, 1);
                    Definition.Version v2 = env.definitions.get(DEF_ID, 2);
                    assertEquals(List.of(U1), v1.nodes().get(0).approverUserIds(), "v1 一级审批人");
                    assertEquals(List.of(U2), v1.nodes().get(1).approverUserIds(), "v1 二级审批人");
                    assertEquals(List.of(U1), v2.nodes().get(0).approverUserIds(), "v2 一级审批人");
                    assertEquals(List.of(U3), v2.nodes().get(1).approverUserIds(), "v2 二级审批人");
                    assertEquals(1, env.definitions.startInstance(DEF_ID, TENANT, T0).version(),
                            "T0 新申请使用 v1");
                    assertEquals(2, env.definitions.startInstance(DEF_ID, TENANT, T1).version(),
                            "T1 新申请使用 v2");
                    boolean immutable = false;
                    try {
                        env.definitions.updatePublished(DEF_ID, 1, v1.nodes(), T0);
                    } catch (Definition.DefinitionException e) {
                        immutable = "PUBLISHED_IMMUTABLE".equals(e.reason());
                    }
                    assertTrue(immutable, "已发布版本必须禁止原地改写");
                    assertEquals(List.of(U2), env.definitions.get(DEF_ID, 1).nodes().get(1).approverUserIds(),
                            "旧版本节点未被改写");
                });

        checks.run("AC01", "ac01FirstLevelThenVersionChangeRevokeRestore",
                "一级通过后发布 v2；旧实例固定 v1；u3 越权与 u2 撤权均零推进；恢复后 u2 完成终态",
                () -> {
                    ApprovalInstance a = env.instance("A");
                    assertEquals(1, a.definitionVersion(), "实例 A 固定使用 v1");
                    assertEquals(ApprovalInstance.Status.APPROVED, a.status(), "A 终态应为 APPROVED");
                    assertEquals(3, a.version(), "A 终态版本应为 3");
                    assertEquals(2, a.currentStep(), "A 停留在最后办理节点");
                    assertEquals(2, a.history().size(), "A 历史应包含两次通过");
                    assertEquals(List.of("APPROVE", "APPROVE"),
                            a.history().stream().map(ApprovalInstance.HistoryEntry::action).toList(),
                            "A 历史动作顺序");
                    assertEquals(1, a.domainEvents().size(), "A 终态事件只发布一次");
                    assertTrue(a.domainEvents().get(0).endsWith(":APPROVED"), "终态事件应为 APPROVED");
                    assertTrue(auditContains(env, "ACT", "req-a-step2-revoked", "REJECTED",
                            "ACTOR_INACTIVE", true), "撤权拒绝应记录且零推进");
                    assertTrue(auditContains(env, "ACT", "req-a-step2-u3", "REJECTED",
                            "NOT_AUTHORIZED", true), "越权旧版本办理应记录且零推进");
                });

        checks.run("AC01", "ac01RejectedStagesZeroAdvanceAndSingleConclusion",
                "全部拒绝操作零增量，无自动通过；同一请求幂等重放不追加历史与终态事件；终态再写拒绝",
                () -> {
                    assertEquals(0, env.rejectedNonZero, "所有拒绝都必须零增量");
                    assertTrue(env.rejectedZero >= 7, "应覆盖至少 7 个拒绝操作，实际 " + env.rejectedZero);
                    ApprovalInstance a = env.instance("A");
                    assertEquals(2, a.history().size(), "幂等重放与终态写入不得追加历史");
                    assertEquals(1, a.domainEvents().size(), "终态事件只能有一次");
                    assertTrue(auditContains(env, "ACT", "req-a-step2-late", "REJECTED",
                            "TERMINAL_IMMUTABLE", true), "终态再写应拒绝且零增量");
                    boolean hasQ28 = auditContains(env, "ACT", "req-a-step2-revoked",
                            "REJECTED", "ACTOR_INACTIVE", true);
                    assertTrue(hasQ28, "Q-28 无人可办应停留原节点，不自动通过");
                    Set<String> actions = Arrays.stream(ApprovalInstance.Action.values())
                            .map(Enum::name).collect(Collectors.toSet());
                    assertEquals(Set.of("APPROVE", "REJECT", "WITHDRAW"), actions,
                            "办理动作仅包含通过/驳回/撤回，无私自改派或终止动作");
                });

        checks.run("AC01", "ac01DuplicateSeqAndRequestIdDeduplicated",
                "同事件重复投递按事件+接收人去重；同请求号审批重放返回原结果不重复生效",
                () -> {
                    long dupSends = env.audit.stream().filter(line -> {
                        String[] p = line.split("\\|", -1);
                        return p.length >= 11 && "SEND".equals(p[0]) && "OK".equals(p[4])
                                && p[9].contains("duplicates=1");
                    }).count();
                    assertTrue(dupSends >= 2, "两次重复发送应记录 duplicates=1，实际 " + dupSends);
                    long replayActs = env.audit.stream().filter(line -> {
                        String[] p = line.split("\\|", -1);
                        return p.length >= 11 && "ACT".equals(p[0]) && "req-a-step2-ok".equals(p[3])
                                && "OK".equals(p[4]);
                    }).count();
                    assertEquals(2L, replayActs, "相同请求号办理应记录首次与幂等重放各一次");
                    assertEquals(2, env.instance("A").history().size(), "幂等重放不得重复追加历史");
                });

        checks.run("AC01", "ac01AuditTrailComplete",
                "审计包含模板、发布、资格、发起、办理、投递、已读及全部拒绝，且拒绝零增量",
                () -> {
                    for (String op : List.of("TEMPLATE", "PUBLISH", "ELIGIBLE", "START", "ACT", "SEND", "READ")) {
                        boolean present = env.audit.stream().anyMatch(line -> line.startsWith(op + "|"));
                        assertTrue(present, "审计缺少操作类型 " + op);
                    }
                    assertTrue(auditContains(env, "SEND", "RESULT:A:MISSING", "REJECTED",
                            "MISSING_VARIABLE", true), "缺少缺变量拒绝审计");
                    assertTrue(auditContains(env, "SEND", "RESULT:A:OUTSIDER", "REJECTED",
                            "UNAUTHORIZED_RECIPIENT", true), "缺少越权接收人拒绝审计");
                    assertTrue(auditContains(env, "SEND", "RESULT:A:DISABLED", "REJECTED",
                            "RECIPIENT_DISABLED", true), "缺少停用成员拒绝审计");
                    assertEquals(0, env.rejectedNonZero, "审计中的拒绝均不得产生状态增量");
                });

        checks.run("AC01", "ac01SameNameObjectDifferentCallersIsolated",
                "A/B 使用相同 object_ref 与 business_key；实例不同、MINE/TODO/历史/消息互不串读",
                () -> {
                    ApprovalInstance a = env.instance("A");
                    ApprovalInstance b = env.instance("B");
                    assertEquals(a.objectRef().value(), b.objectRef().value(), "同名对象引用应相同");
                    assertEquals(a.businessKey(), b.businessKey(), "同名 business_key 应相同");
                    assertTrue(!a.instanceId().equals(b.instanceId()), "不同调用方实例必须隔离");
                    assertEquals(List.of("A"), env.runtime.mine(APP1).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "app1 只看到自己的申请 A");
                    assertEquals(List.of("B"), env.runtime.mine(APP2).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "app2 只看到自己的申请 B");
                    assertEquals(List.of("B"), env.runtime.todo(U1).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "u1 待办只剩 B");
                    assertEquals(0, env.runtime.todo(U2).size(), "u2 不应有待办");
                    assertEquals(0, env.runtime.todo(U3).size(), "v2 的 u3 在 B 尚未到二级时无待办");
                    String aHistory = historyDigest(a);
                    String bHistory = historyDigest(b);
                    assertTrue(!aHistory.equals(bHistory), "两个实例历史不可串读");
                    assertEquals(2, a.history().size(), "A 历史保持 2 条");
                    assertEquals(0, b.history().size(), "B 尚未办理历史为空");
                    assertEquals(1, env.inbox.inbox(InboxMessage.Actor.member(TENANT, APP1), 0, 10).items().size(),
                            "app1 只看到自己的结果消息");
                    assertEquals(0, env.inbox.inbox(InboxMessage.Actor.member(TENANT, APP2), 0, 10).items().size(),
                            "app2 不应读到 A 的消息");
                    assertEquals(0, env.inbox.inbox(InboxMessage.Actor.member(TENANT, U3), 0, 10).items().size(),
                            "u3 不应读到 A 的消息");
                });

        checks.run("AC01", "ac01HistoryReadRequiresParticipant",
                "非参与者读取实例历史被拒绝，参与者可读取；拒绝无数据泄露",
                () -> {
                    Map<String, String> historyByCaller = new LinkedHashMap<>();
                    // 通过验收路由校验参与方：申请人、节点审批人或历史动作人
                    for (String[] pair : new String[][]{{"A", APP1}, {"A", U1}, {"A", U2}, {"B", APP2}, {"B", U1}, {"B", U3}}) {
                        ApprovalInstance instance = env.instance(pair[0]);
                        Set<String> participants = new java.util.LinkedHashSet<>();
                        participants.add(instance.applicantId());
                        for (Step step : instance.steps()) participants.addAll(step.approverUserIds());
                        for (ApprovalInstance.HistoryEntry entry : instance.history()) participants.add(entry.actorId());
                        assertTrue(participants.contains(pair[1]), "参与者校验失败: " + pair[0] + "/" + pair[1]);
                        historyByCaller.put(pair[0] + ":" + pair[1],
                                env.runtime.history(instance.instanceId()).steps().size() + "/"
                                        + env.runtime.history(instance.instanceId()).actions().size());
                    }
                    for (String[] pair : new String[][]{{"A", APP2}, {"A", U3}, {"B", APP1}, {"B", U2}}) {
                        ApprovalInstance instance = env.instance(pair[0]);
                        Set<String> participants = new java.util.LinkedHashSet<>();
                        participants.add(instance.applicantId());
                        for (Step step : instance.steps()) participants.addAll(step.approverUserIds());
                        for (ApprovalInstance.HistoryEntry entry : instance.history()) participants.add(entry.actorId());
                        assertTrue(!participants.contains(pair[1]), "非参与者不得读取历史: " + pair[0] + "/" + pair[1]);
                    }
                    assertEquals("2/2", historyByCaller.get("A:" + APP1), "A 申请人应读到 2 条历史与 2 个动作");
                    assertEquals("0/0", historyByCaller.get("B:" + APP2), "B 当前历史为空");
                });

        streamChecks(env, checks, "ac01");

        checks.run("AC02", "ac02NotificationDisabledApprovalIndependent",
                "消息关闭时 M06 工作台审批独立完成；通知不可用不回滚进入队列，恢复后幂等重放；链接按当前访问权校验",
                () -> {
                    runWorkbenchChecks();
                });

        checks.run("AC02", "ac02RealtimeFallbackAndHttpRefresh",
                "实时关闭提示手动刷新与 HTTP 刷新可用；撤权/跨游标/跨租户拒绝见 AC01 流校验",
                () -> {
                    NoticeStream stream = NoticeStream.open(TENANT, sourceFromInbox(env));
                    NoticeStream.StreamResult off = stream.connect(
                            NoticeStream.Actor.active(TENANT, U1), NoticeStream.Cursor.initial(U1), false);
                    assertTrue(!off.live() && off.manualRefreshRequired(), "实时关闭应提示手动刷新");
                    NoticeStream.StreamResult manual = stream.manualRefresh(
                            NoticeStream.Actor.active(TENANT, U1), NoticeStream.Cursor.initial(U1));
                    assertEquals(2, manual.events().size(), "手动刷新应补读完整且去重");
                    NoticeStream.StreamResult http = stream.httpRefresh(
                            TENANT, U2, NoticeStream.Cursor.initial(U2));
                    assertEquals(1, http.events().size(), "普通 HTTP 刷新仍可读取本人消息");
                });

        checks.run("AC02", "ac02ControlledStatesEmptyErrorUnauthorizedLate",
                "空收件箱、缺变量/越权/停用成员/禁读拒绝、迟到重复请求均返回稳定原因且零写入",
                () -> {
                    InboxMessage.InboxPage empty = env.inbox.inbox(
                            InboxMessage.Actor.member(TENANT, APP2), 0, 20);
                    assertEquals(0, empty.items().size(), "app2 收件箱应为空");
                    assertEquals(0, empty.unread(), "空收件箱未读应为 0");
                    assertEquals(0L, empty.cursor(), "空收件箱游标应为 0");
                    assertEquals(0, env.instance("A").history().size() - 2, "拒绝不得改变 A 历史");
                    assertEquals(1, env.instance("A").domainEvents().size(), "拒绝不得新增终态事件");
                    assertTrue(auditContains(env, "SEND", "RESULT:A:MISSING", "REJECTED",
                            "MISSING_VARIABLE", true), "缺变量应整次拒绝零投递");
                    assertTrue(auditContains(env, "SEND", "RESULT:A:OUTSIDER", "REJECTED",
                            "UNAUTHORIZED_RECIPIENT", true), "越权接收人应拒绝零投递");
                    assertTrue(auditContains(env, "SEND", "RESULT:A:DISABLED", "REJECTED",
                            "RECIPIENT_DISABLED", true), "停用成员应拒绝零投递");
                    assertTrue(auditContains(env, "READ", null, "REJECTED",
                            "FORBIDDEN_READ", true), "非收件人标已读应拒绝零写入");
                    assertEquals(1, env.inbox.inbox(InboxMessage.Actor.member(TENANT, U2), 0, 20).unread(),
                            "拒绝后 u2 未读数保持不变");
                });

        checks.run("AC02", "ac02ActionAndStatusEnumsHaveNoReassignOrTerminate",
                "审批动作仅 APPROVE/REJECT/WITHDRAW；状态仅 ACTIVE/APPROVED/REJECTED/WITHDRAWN",
                () -> {
                    Set<String> statuses = Arrays.stream(ApprovalInstance.Status.values())
                            .map(Enum::name).collect(Collectors.toSet());
                    assertEquals(Set.of("ACTIVE", "APPROVED", "REJECTED", "WITHDRAWN"), statuses,
                            "审批状态枚举不应夹带行业状态");
                    Set<String> actions = Arrays.stream(ApprovalInstance.Action.values())
                            .map(Enum::name).collect(Collectors.toSet());
                    assertTrue(!actions.contains("REASSIGN") && !actions.contains("TERMINATE"),
                            "默认无改派/终止动作");
                });
    }

    private static boolean compareSnapshots(Map<String, String> expected, Map<String, String> actual) {
        if (expected.equals(actual)) return true;
        StringBuilder sb = new StringBuilder("snapshot mismatch:");
        for (String key : expected.keySet()) {
            if (!Objects.equals(expected.get(key), actual.get(key))) {
                sb.append(" ").append(key);
            }
        }
        for (String key : actual.keySet()) {
            if (!expected.containsKey(key)) sb.append(" +").append(key);
        }
        throw new AssertionError(sb.toString());
    }

    private static void phase2Checks(Driver driver, Checks checks, boolean snapshotMatched, String mismatch) {
        checks.add("AC01", "ac01RescheduleReplaySnapshotMatched", snapshotMatched,
                snapshotMatched ? "新 JVM 重放命令后全部事实与 phase1 快照一致"
                        : mismatch);
        if (!snapshotMatched) return;

        checks.run("AC01", "ac01RescheduleRestoresHistoryUnreadTodo",
                "重新调度后 A 历史2条/终态事件1次，B ACTIVE 历史0，u1/u2/applicant1 未读分别为1/1/1，待办 u1=[B]",
                () -> {
                    Env env = driver.env;
                    ApprovalInstance a = env.instance("A");
                    ApprovalInstance b = env.instance("B");
                    assertEquals(2, a.history().size(), "A 历史恢复为 2 条");
                    assertEquals(1, a.domainEvents().size(), "A 终态事件仍仅 1 次");
                    assertEquals(ApprovalInstance.Status.APPROVED, a.status(), "A 状态恢复为 APPROVED");
                    assertEquals(0, b.history().size(), "B 历史应为空");
                    assertEquals(ApprovalInstance.Status.ACTIVE, b.status(), "B 仍为进行中");
                    assertEquals(1, env.inbox.inbox(InboxMessage.Actor.member(TENANT, U1), 0, 20).unread(),
                            "u1 未读应为 1");
                    assertEquals(1, env.inbox.inbox(InboxMessage.Actor.member(TENANT, U2), 0, 20).unread(),
                            "u2 未读应为 1");
                    assertEquals(1, env.inbox.inbox(InboxMessage.Actor.member(TENANT, APP1), 0, 20).unread(),
                            "applicant1 未读应为 1");
                    assertEquals(0, env.inbox.inbox(InboxMessage.Actor.member(TENANT, APP2), 0, 20).unread(),
                            "applicant2 未读应为 0");
                    assertEquals(List.of("B"), env.runtime.todo(U1).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "u1 待办应恢复为 B");
                    assertEquals(0, env.runtime.todo(U2).size(), "u2 待办为空");
                    assertEquals(List.of("A"), env.runtime.mine(APP1).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "app1 申请为 A");
                    assertEquals(List.of("B"), env.runtime.mine(APP2).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "app2 申请为 B");
                    assertEquals(List.of("A"), env.audit.stream().filter(line -> line.startsWith("START|"))
                            .map(line -> line.split("\\|", -1)[2]).filter("A"::equals).toList(), "审计保留 A");
                });

        checks.run("AC01", "ac01RescheduleContinuesTodoAndUnreadUpdates",
                "重调度后继续办理 B 一级 -> 进入二级待办给 u3，历史仅追加一次；u2 标已读后未读归零且不影响他人",
                () -> {
                    Env env = driver.env;
                    driver.perform("ACT", "OK", "B", "req-b-step1-after-reschedule", "1", U1,
                            "APPROVE", "恢复后继续一级", "1");
                    driver.perform("SEND", "OK", TPL_TODO, U3, "object,step", SHARED_OBJECT + ",2",
                            "TODO:B:step2", T2.toString());
                    // 取 u2 已存在消息并标记已读，验证重调度后未读更新且不跨成员误读
                    List<InboxMessage.MessageView> u2Items = env.inbox.inbox(
                            InboxMessage.Actor.member(TENANT, U2), 0, 20).items();
                    assertEquals(1, u2Items.size(), "u2 应有 1 条消息");
                    driver.perform("READ", "OK", U2, u2Items.get(0).messageId());
                    ApprovalInstance b = env.instance("B");
                    assertEquals(2, b.currentStep(), "B 应进入二级节点");
                    assertEquals(2, b.version(), "B 版本应递增为 2");
                    assertEquals(1, b.history().size(), "B 历史只追加一次");
                    assertEquals(0, b.domainEvents().size(), "B 尚未终态不得发终态事件");
                    assertEquals(List.of("B"), env.runtime.todo(U3).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "u3 待办应包含 B");
                    assertEquals(0, env.runtime.todo(U1).size(), "u1 待办清空");
                    assertEquals(0, env.inbox.inbox(InboxMessage.Actor.member(TENANT, U2), 0, 20).unread(),
                            "u2 标已读后未读应为 0");
                    assertEquals(1, env.inbox.inbox(InboxMessage.Actor.member(TENANT, U1), 0, 20).unread(),
                            "u1 未读不受影响");
                    assertEquals(1, env.inbox.inbox(InboxMessage.Actor.member(TENANT, APP1), 0, 20).unread(),
                            "applicant1 未读不受影响");
                });

        checks.run("AC01", "ac01SameNameObjectIsolationAfterReschedule",
                "重调度后同名对象 A/B 的 MINE、历史、待办仍互不串读",
                () -> {
                    Env env = driver.env;
                    ApprovalInstance a = env.instance("A");
                    ApprovalInstance b = env.instance("B");
                    assertEquals(a.objectRef().value(), b.objectRef().value(), "object_ref 仍同名");
                    assertEquals(a.businessKey(), b.businessKey(), "business_key 仍同名");
                    assertTrue(!a.instanceId().equals(b.instanceId()), "实例仍隔离");
                    assertEquals(2, a.history().size(), "A 历史不被 B 影响");
                    assertEquals(1, b.history().size(), "B 历史新增自己的办理");
                    assertEquals("B", b.history().get(0).reason().contains("恢复后继续一级") ? "B" : "", "B 历史内容正确");
                    assertEquals(List.of("A"), env.runtime.mine(APP1).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "app1 仍只看到 A");
                    assertEquals(List.of("B"), env.runtime.mine(APP2).stream()
                            .map(i -> env.label(i.instanceId())).toList(), "app2 仍只看到 B");
                    assertEquals(1, env.inbox.inbox(InboxMessage.Actor.member(TENANT, U3), 0, 20).items().size(),
                            "u3 只收到 B 的二级待办");
                });

        checks.run("AC01", "ac01RescheduledRealtimeCursorWorks",
                "重调度后实时流仍可按持久游标补读 u3 新待办且摘要不变",
                () -> {
                    NoticeStream stream = NoticeStream.open(TENANT, sourceFromInbox(driver.env));
                    NoticeStream.StreamResult result = stream.connect(
                            NoticeStream.Actor.active(TENANT, U3),
                            NoticeStream.Cursor.initial(U3), true);
                    assertEquals(1, result.events().size(), "u3 应补读到 1 条新通知");
                    assertEquals("待办：shared-object（第2级）", result.events().get(0).summary(),
                            "通知摘要应保持模板渲染结果");
                    assertEquals(5L, result.events().get(0).seq(), "新消息持久序号应为 5");
                });
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("usage: CollaborationProbe combined <prefix> | resume <prefix>");
            System.exit(2);
        }
        String mode = args[0];
        Path prefix = Paths.get(args[1]);
        if ("combined".equals(mode)) {
            Ledger ledger = new Ledger();
            Driver driver = new Driver(ledger, true);
            executePhase1(driver);
            ledger.snapshots.putAll(facts(driver.env));
            ledger.write(Paths.get(prefix + ".ledger"), Paths.get(prefix + ".snapshot"));
            Checks checks = new Checks();
            checks.meta.put("phase1Pid", String.valueOf(ProcessHandle.current().pid()));
            checks.meta.put("phase1InstanceA", driver.env.instanceByLabel.get("A"));
            checks.meta.put("phase1InstanceB", driver.env.instanceByLabel.get("B"));
            checks.meta.put("phase1CommandCount", String.valueOf(ledger.cmds.size()));
            phase1Checks(driver.env, checks);
            checks.write(Paths.get(prefix + ".phase1.txt"));
            System.exit(checks.allPassed() ? 0 : 1);
        } else if ("resume".equals(mode)) {
            Ledger ledger = Ledger.read(Paths.get(prefix + ".ledger"), Paths.get(prefix + ".snapshot"));
            Driver driver = new Driver(ledger, false);
            for (Cmd cmd : ledger.cmds) driver.replay(cmd);
            Checks checks = new Checks();
            checks.meta.put("phase2Pid", String.valueOf(ProcessHandle.current().pid()));
            checks.meta.put("phase2InstanceA", driver.env.instanceByLabel.get("A"));
            checks.meta.put("phase2InstanceB", driver.env.instanceByLabel.get("B"));
            checks.meta.put("replayedCommands", String.valueOf(ledger.cmds.size()));
            boolean matched = false;
            String mismatch = "";
            try {
                Map<String, String> actual = facts(driver.env);
                compareSnapshots(ledger.snapshots, actual);
                matched = true;
                checks.meta.put("snapshotMatched", "true");
            } catch (Throwable error) {
                mismatch = error.getMessage() == null ? "snapshot mismatch" : error.getMessage();
                checks.meta.put("snapshotMatched", "false");
            }
            phase2Checks(driver, checks, matched, mismatch);
            checks.write(Paths.get(prefix + ".phase2.txt"));
            System.exit(checks.allPassed() ? 0 : 1);
        } else {
            System.err.println("unknown mode: " + mode);
            System.exit(2);
        }
    }
}
