package hh.receipts.application;

import hh.receipts.domain.Observation;
import hh.receipts.domain.Observation.Status;
import hh.receipts.domain.Observation.TrafficMeasure;
import hh.receipts.domain.Observation.TrafficView;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * V02 版本中心回执应用服务：汇合声明（API-071 platform.yaml 目标）、构建清单（API-072 有效 POM/依赖/锁/构建记录实际）
 * 与 K8s 部署回执（API-073 实例批次/镜像/配置/迁移/流量），按环境并列展示三列事实并断言混合状态。
 * 逐批保留观测时间，缺回执或矛盾标待核实，禁止以最高版本覆盖。
 */
public final class ReceiptService {
    private static final Pattern TOKEN = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,63}$");
    private static final Pattern SEMVER = Pattern.compile(
            "^(0|[1-9]\\d*)\\.(0|[1-9]\\d*)\\.(0|[1-9]\\d*)(-[0-9A-Za-z.-]+)?(\\+[0-9A-Za-z.-]+)?$");
    private static final Pattern DIGEST = Pattern.compile("^[a-f0-9]{64}$");
    private static final Pattern PAIR = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}@[0-9A-Za-z][0-9A-Za-z._-]{0,31}$");

    /** 稳定错误码。 */
    public enum ErrorCode {
        INVALID_INPUT, UNAUTHORIZED, DECLARATION_CONFLICT, BUILD_CONFLICT
    }

    public static final class ReceiptException extends RuntimeException {
        private final ErrorCode errorCode;

        public ReceiptException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** 发布集成权限端口。 */
    public interface PublisherAuthPort {
        boolean canPublish(String actor, String appId, String env);
    }

    /** API-071 声明命令：目标基线、能力清单、责任人与修订号。 */
    public record DeclarationCommand(String appId, String env, String revisionId, String ownerId, String baseline,
                                     List<String> capabilities) {
    }

    /** API-071 回执：稳定声明标识、版本号与请求号。 */
    public record Declaration(String id, String appId, String env, String revisionId, String ownerId, String baseline,
                              List<String> capabilities, int version, String requestId, Instant createdAt) {
    }

    /** API-072 构建清单命令：有效 POM/解析依赖/前端锁/构建记录解析出的实际版本与摘要。 */
    public record BuildCommand(String appId, String env, String revisionId, String digest, List<String> resolvedPairs,
                               String evidenceRef, boolean activated) {
    }

    /** API-072 回执：构建清单记录（未启用构建不改变当前运行版本）。 */
    public record BuildRecord(String id, String appId, String env, String revisionId, String digest,
                              List<String> resolvedPairs, String evidenceRef, boolean activated, int version,
                              String requestId, Instant createdAt) {
    }

    /** API-073 回执提交结果：状态与问题清单。 */
    public record ReceiptResult(String id, String status, List<String> issues, int version, String requestId,
                                boolean idempotent) {
    }

    /** 单批次汇合事实：保留摘要、镜像、配置、迁移、副本、流量占比与逐批观测时间。 */
    public record BatchFact(String batchId, String digest, String image, String configDigest, String migration,
                            int readyReplicas, int desiredReplicas, TrafficView traffic, Instant observedAt,
                            String status, List<String> issues, int receiptCount, boolean conflict) {
    }

    /** 环境汇合状态：已收敛单一版本 / 多批次混合在线 / 需核实 / 未知（缺回执或无法证明全量切换）。 */
    public enum EnvironmentState {
        SINGLE, MIXED, NEEDS_VERIFICATION, UNKNOWN
    }

    /** 按环境并列展示的三列事实：声明目标、当前启用构建、集群观测批次与混合状态断言。 */
    public record EnvironmentReport(String appId, String env, Declaration declaration, BuildRecord build,
                                    List<BatchFact> batches, EnvironmentState state, Double measuredTotalRatio,
                                    boolean fullSwitchProven, List<String> issues, Instant computedAt) {
    }

    private final PublisherAuthPort auth;
    private final Map<String, List<Declaration>> declarations = new LinkedHashMap<>();
    private final Map<String, Declaration> declarationByRequest = new LinkedHashMap<>();
    private final Map<String, List<BuildRecord>> builds = new LinkedHashMap<>();
    private final Map<String, BuildRecord> buildByRequest = new LinkedHashMap<>();
    private final Map<String, List<Observation>> observations = new LinkedHashMap<>();
    private final Map<String, ReceiptResult> receiptByRequest = new LinkedHashMap<>();
    private final Map<String, Set<String>> conflictBatches = new LinkedHashMap<>();
    private final Map<String, Set<String>> conflictReasons = new LinkedHashMap<>();

    public ReceiptService(PublisherAuthPort auth) {
        if (auth == null) {
            throw new ReceiptException(ErrorCode.INVALID_INPUT, "auth port required");
        }
        this.auth = auth;
    }

    private static String key(String appId, String env) {
        return appId + "|" + env;
    }

    // ---------- API-071 声明 ----------

    /** 登记声明目标：同一修订同内容幂等；同修订不同基线/能力/责任人冲突零写；新修订追加版本号。 */
    public Declaration declare(DeclarationCommand cmd, String requestId, Instant now) {
        if (cmd == null || now == null || !token(requestId) || !token(cmd.appId()) || !token(cmd.env())
                || !token(cmd.revisionId()) || !token(cmd.ownerId()) || cmd.baseline() == null
                || !SEMVER.matcher(cmd.baseline()).matches() || cmd.capabilities() == null) {
            throw new ReceiptException(ErrorCode.INVALID_INPUT, "invalid declaration");
        }
        List<String> capabilities = new ArrayList<>();
        for (String capability : cmd.capabilities()) {
            if (!token(capability)) {
                throw new ReceiptException(ErrorCode.INVALID_INPUT, "invalid capability");
            }
            capabilities.add(capability);
        }
        if (!auth.canPublish(cmd.ownerId(), cmd.appId(), cmd.env())) {
            throw new ReceiptException(ErrorCode.UNAUTHORIZED, "publisher not authorized");
        }
        String envKey = key(cmd.appId(), cmd.env());
        Declaration replay = declarationByRequest.get(requestId);
        if (replay != null) {
            return replay;
        }
        List<Declaration> list = declarations.computeIfAbsent(envKey, k -> new ArrayList<>());
        for (Declaration existing : list) {
            if (existing.revisionId().equals(cmd.revisionId())) {
                if (existing.baseline().equals(cmd.baseline()) && existing.capabilities().equals(capabilities)
                        && existing.ownerId().equals(cmd.ownerId())) {
                    declarationByRequest.put(requestId, existing);
                    return existing;
                }
                throw new ReceiptException(ErrorCode.DECLARATION_CONFLICT, "same revision with different declaration");
            }
        }
        String id = "decl-" + sha256Hex(cmd.appId() + "|" + cmd.env() + "|" + cmd.revisionId()).substring(0, 12);
        Declaration created = new Declaration(id, cmd.appId(), cmd.env(), cmd.revisionId(), cmd.ownerId(),
                cmd.baseline(), List.copyOf(capabilities), list.size() + 1, requestId, now);
        list.add(created);
        declarationByRequest.put(requestId, created);
        return created;
    }

    // ---------- API-072 构建清单 ----------

    /** 登记构建清单：同修订同摘要同证据幂等；同修订不同内容冲突零写；未启用构建仅留档不改变当前构建列。 */
    public BuildRecord registerBuild(String actor, BuildCommand cmd, String requestId, Instant now) {
        if (cmd == null || now == null || !token(requestId) || !token(actor) || !token(cmd.appId()) || !token(cmd.env())
                || !token(cmd.revisionId()) || cmd.digest() == null || !DIGEST.matcher(cmd.digest()).matches()
                || cmd.resolvedPairs() == null || cmd.resolvedPairs().isEmpty() || !token(cmd.evidenceRef())) {
            throw new ReceiptException(ErrorCode.INVALID_INPUT, "invalid build command");
        }
        List<String> pairs = new ArrayList<>();
        for (String pair : cmd.resolvedPairs()) {
            if (pair == null || !PAIR.matcher(pair).matches()) {
                throw new ReceiptException(ErrorCode.INVALID_INPUT, "invalid resolved pair");
            }
            pairs.add(pair);
        }
        if (!auth.canPublish(actor, cmd.appId(), cmd.env())) {
            throw new ReceiptException(ErrorCode.UNAUTHORIZED, "publisher not authorized");
        }
        BuildRecord replay = buildByRequest.get(requestId);
        if (replay != null) {
            return replay;
        }
        String envKey = key(cmd.appId(), cmd.env());
        List<BuildRecord> list = builds.computeIfAbsent(envKey, k -> new ArrayList<>());
        for (BuildRecord existing : list) {
            if (existing.revisionId().equals(cmd.revisionId())) {
                if (existing.digest().equals(cmd.digest()) && existing.resolvedPairs().equals(pairs)
                        && existing.evidenceRef().equals(cmd.evidenceRef()) && existing.activated() == cmd.activated()) {
                    buildByRequest.put(requestId, existing);
                    return existing;
                }
                throw new ReceiptException(ErrorCode.BUILD_CONFLICT, "same revision with different build manifest");
            }
        }
        String id = "bld-" + sha256Hex(cmd.appId() + "|" + cmd.env() + "|" + cmd.revisionId()).substring(0, 12);
        BuildRecord created = new BuildRecord(id, cmd.appId(), cmd.env(), cmd.revisionId(), cmd.digest(),
                List.copyOf(pairs), cmd.evidenceRef(), cmd.activated(), list.size() + 1, requestId, now);
        list.add(created);
        buildByRequest.put(requestId, created);
        return created;
    }

    // ---------- API-073 部署回执 ----------

    /**
     * 提交集群核验批次回执：追加保存，绝不覆盖历史；同批次摘要/元数据矛盾、缺回执、过期、来源不可信
     * 均标 NEEDS_VERIFICATION；仅最新 Pod 或副本数量不足/无流量证据不能证明全量切换。
     */
    public ReceiptResult submitReceipt(String actor, Observation observation, String requestId, Instant now) {
        validateReceipt(actor, observation, requestId, now);
        if (!auth.canPublish(actor, observation.appId(), observation.env())) {
            throw new ReceiptException(ErrorCode.UNAUTHORIZED, "publisher not authorized");
        }
        ReceiptResult replay = receiptByRequest.get(requestId);
        if (replay != null) {
            return new ReceiptResult(replay.id(), replay.status(), replay.issues(), replay.version(), replay.requestId(), true);
        }
        String envKey = key(observation.appId(), observation.env());
        List<Observation> history = observations.computeIfAbsent(envKey, k -> new ArrayList<>());
        Set<String> conflicts = new LinkedHashSet<>();
        for (Observation existing : history) {
            if (!existing.batchId().equals(observation.batchId())) {
                continue;
            }
            if (!existing.digest().equals(observation.digest())) {
                conflicts.add("DIGEST_CONFLICT");
            } else if (!existing.image().equals(observation.image())
                    || !existing.configDigest().equals(observation.configDigest())
                    || !existing.migration().equals(observation.migration())) {
                conflicts.add("METADATA_CONFLICT");
            }
        }
        if (!conflicts.isEmpty()) {
            conflictBatches.computeIfAbsent(envKey, k -> new LinkedHashSet<>()).add(observation.batchId());
            conflictReasons.computeIfAbsent(envKey + "|" + observation.batchId(), k -> new LinkedHashSet<>()).addAll(conflicts);
        }
        int version = history.size() + 1;
        String id = "rcpt-" + sha256Hex(envKey + "|" + observation.batchId() + "|" + observation.digest() + "|"
                + observation.observedAt() + "|" + version).substring(0, 12);
        history.add(observation);
        List<String> issues = new ArrayList<>(observation.issues(now));
        issues.addAll(conflicts);
        Status status = conflicts.isEmpty() ? observation.status(now) : Status.NEEDS_VERIFICATION;
        ReceiptResult result = new ReceiptResult(id, status.name(), List.copyOf(issues), version, requestId, false);
        receiptByRequest.put(requestId, result);
        return result;
    }

    // ---------- 环境三列事实汇合 ----------

    /** 汇合环境报告：声明目标、启用构建、最新逐批集群观测并列，保留每批明细与真实流量占比并断言混合状态。 */
    public EnvironmentReport report(String appId, String env, Instant now) {
        if (!token(appId) || !token(env) || now == null) {
            throw new ReceiptException(ErrorCode.INVALID_INPUT, "invalid report key");
        }
        String envKey = key(appId, env);
        List<Declaration> decls = declarations.getOrDefault(envKey, List.of());
        Declaration declaration = decls.isEmpty() ? null : decls.get(decls.size() - 1);
        List<BuildRecord> buildList = builds.getOrDefault(envKey, List.of());
        BuildRecord activeBuild = null;
        for (int i = buildList.size() - 1; i >= 0; i--) {
            if (buildList.get(i).activated()) {
                activeBuild = buildList.get(i);
                break;
            }
        }
        List<Observation> history = observations.getOrDefault(envKey, List.of());
        Map<String, Observation> latestByBatch = new LinkedHashMap<>();
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (Observation observation : history) {
            latestByBatch.put(observation.batchId(), observation);
            counts.merge(observation.batchId(), 1, Integer::sum);
        }
        Set<String> conflicts = conflictBatches.getOrDefault(envKey, Set.of());
        List<BatchFact> facts = new ArrayList<>();
        Set<String> environmentIssues = new LinkedHashSet<>();
        Set<String> digests = new HashSet<>();
        boolean anyNeedsVerification = false;
        boolean allMeasured = true;
        boolean allReplicaComplete = true;
        double measuredSum = 0.0;
        for (Observation observation : latestByBatch.values()) {
            List<String> issues = new ArrayList<>(observation.issues(now));
            boolean conflict = conflicts.contains(observation.batchId());
            if (conflict) {
                issues.addAll(conflictReasons.getOrDefault(envKey + "|" + observation.batchId(), Set.of()));
            }
            Status status = conflict ? Status.NEEDS_VERIFICATION : observation.status(now);
            TrafficView traffic = observation.traffic();
            if (traffic.measure() == TrafficMeasure.MEASURED) {
                measuredSum += traffic.ratio();
            } else {
                allMeasured = false;
            }
            if (observation.readyReplicas() < observation.desiredReplicas() || observation.latestPodOnly()) {
                allReplicaComplete = false;
            }
            if (status == Status.NEEDS_VERIFICATION) {
                anyNeedsVerification = true;
            }
            digests.add(observation.digest());
            facts.add(new BatchFact(observation.batchId(), observation.digest(), observation.image(),
                    observation.configDigest(), observation.migration(), observation.readyReplicas(),
                    observation.desiredReplicas(), traffic, observation.observedAt(), status.name(),
                    List.copyOf(issues), counts.getOrDefault(observation.batchId(), 1), conflict));
            environmentIssues.addAll(issues);
        }
        EnvironmentState state;
        Double totalRatio = null;
        boolean fullSwitchProven = false;
        if (facts.isEmpty()) {
            state = EnvironmentState.UNKNOWN;
            environmentIssues.add("NO_RECEIPT");
        } else if (anyNeedsVerification) {
            state = EnvironmentState.NEEDS_VERIFICATION;
        } else if (measuredSum > 1.0001) {
            state = EnvironmentState.NEEDS_VERIFICATION;
            environmentIssues.add("TRAFFIC_SUM_INVALID");
            totalRatio = allMeasured ? round6(measuredSum) : null;
        } else if (digests.size() > 1) {
            state = EnvironmentState.MIXED;
            totalRatio = allMeasured ? round6(measuredSum) : null;
        } else {
            // 单一摘要：只有真实流量占比合计为 1.0 且副本齐整、非仅最新 Pod 才证明全量切换
            if (allMeasured) {
                totalRatio = round6(measuredSum);
            }
            if (allMeasured && allReplicaComplete && totalRatio != null && Math.abs(totalRatio - 1.0) <= 0.001) {
                state = EnvironmentState.SINGLE;
                fullSwitchProven = true;
            } else {
                state = EnvironmentState.UNKNOWN;
                environmentIssues.add("FULL_SWITCH_NOT_PROVEN");
            }
        }
        if (!allMeasured) {
            totalRatio = null;
        }
        return new EnvironmentReport(appId, env, declaration, activeBuild, List.copyOf(facts), state, totalRatio,
                fullSwitchProven, List.copyOf(environmentIssues), now);
    }

    // ---------- 只读查询（证据与测试辅助） ----------

    public List<Declaration> declarations(String appId, String env) {
        return List.copyOf(declarations.getOrDefault(key(appId, env), List.of()));
    }

    public List<BuildRecord> builds(String appId, String env) {
        return List.copyOf(builds.getOrDefault(key(appId, env), List.of()));
    }

    /** 追加式观测历史：按提交顺序保留每批次每次观测，不按最高版本覆盖。 */
    public List<Observation> history(String appId, String env) {
        return List.copyOf(observations.getOrDefault(key(appId, env), List.of()));
    }

    private static void validateReceipt(String actor, Observation o, String requestId, Instant now) {
        if (o == null || now == null || !token(actor) || !token(requestId) || !token(o.appId()) || !token(o.env())
                || !token(o.batchId()) || o.digest() == null || !DIGEST.matcher(o.digest()).matches()
                || o.observedAt() == null || o.expiresAt() == null || !o.expiresAt().isAfter(o.observedAt())
                || o.source() == null || o.source().isBlank() || o.readyReplicas() < 0 || o.desiredReplicas() <= 0
                || o.readyReplicas() > o.desiredReplicas()) {
            throw new ReceiptException(ErrorCode.INVALID_INPUT, "invalid receipt observation");
        }
        if (Boolean.TRUE.equals(o.trafficMeasured())
                && (o.trafficRatio() == null || o.trafficRatio() < 0.0 || o.trafficRatio() > 1.0)) {
            throw new ReceiptException(ErrorCode.INVALID_INPUT, "invalid traffic ratio");
        }
    }

    private static boolean token(String value) {
        return value != null && TOKEN.matcher(value).matches();
    }

    private static double round6(double value) {
        return Math.round(value * 1_000_000.0) / 1_000_000.0;
    }

    private static String sha256Hex(String text) {
        try {
            return java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }
}
