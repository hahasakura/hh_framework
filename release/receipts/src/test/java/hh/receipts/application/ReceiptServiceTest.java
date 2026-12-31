package hh.receipts.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.receipts.application.ReceiptService.BatchFact;
import hh.receipts.application.ReceiptService.BuildCommand;
import hh.receipts.application.ReceiptService.BuildRecord;
import hh.receipts.application.ReceiptService.Declaration;
import hh.receipts.application.ReceiptService.DeclarationCommand;
import hh.receipts.application.ReceiptService.EnvironmentReport;
import hh.receipts.application.ReceiptService.EnvironmentState;
import hh.receipts.application.ReceiptService.ErrorCode;
import hh.receipts.application.ReceiptService.ReceiptException;
import hh.receipts.application.ReceiptService.ReceiptResult;
import hh.receipts.domain.Observation;
import hh.receipts.domain.Observation.TrafficMeasure;
import hh.receipts.domain.Observation.TrafficView;
import java.time.Instant;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

/** V02 声明/构建清单/集群回执三列汇合测试：逐批明细、真实流量占比/未知、混合状态、缺/过期/不可信/冲突核实与防覆盖。 */
class ReceiptServiceTest {
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final String APP = "A";
    private static final String ENV_TEST = "test";
    private static final String DIGEST_A = "a".repeat(64);
    private static final String DIGEST_B = "b".repeat(64);
    private static final String DIGEST_C = "c".repeat(64);
    private static final Set<String> PUBLISHERS = Set.of("team1", "team-ci");

    private static ReceiptService service() {
        return new ReceiptService((actor, appId, env) -> PUBLISHERS.contains(actor) && APP.equals(appId)
                && (ENV_TEST.equals(env) || "prod".equals(env)));
    }

    private static Instant sec(long value) {
        return T0.plusSeconds(value);
    }

    private static ReceiptException expect(ErrorCode code, Runnable action) {
        ReceiptException error = assertThrows(ReceiptException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static DeclarationCommand declarationCommand(String revision, String baseline, List<String> capabilities) {
        return new DeclarationCommand(APP, ENV_TEST, revision, "team1", baseline, capabilities);
    }

    private static Declaration declare(ReceiptService s, String revision, String requestId, Instant now) {
        return s.declare(declarationCommand(revision, "1.0.0", List.of("messages.bulk")), requestId, now);
    }

    private static BuildRecord build(ReceiptService s, String revision, String digest, boolean activated, String requestId, Instant now) {
        return s.registerBuild("team1", new BuildCommand(APP, ENV_TEST, revision, digest,
                List.of("message-sdk@1.1.0", "order-service@3.1.0"), "build-record-" + revision, activated), requestId, now);
    }

    /** 构造一条默认完整、可信、1 小时有效、副本齐整的批次回执。 */
    private static Observation observation(String batchId, String digest, double ratio, String requestIdSuffix, Instant observedAt) {
        return new Observation(APP, ENV_TEST, batchId, digest, "registry.local/hh/app@" + digest.substring(0, 8),
                "cfg-" + digest.substring(0, 8), "mig-" + digest.substring(0, 8), 3, 3, true, ratio, "gateway-access-log",
                false, "receipt-" + batchId + "-" + requestIdSuffix, "k8s-verify", true, observedAt, observedAt.plusSeconds(3600));
    }

    private static BatchFact fact(EnvironmentReport report, String batchId) {
        return report.batches().stream().filter(b -> b.batchId().equals(batchId)).findFirst().orElseThrow();
    }

    // ---------- AC01 ----------

    @Test
    void ac01TwoBatchesDifferentDigestsPreserveDetailsAndMeasuredTrafficShares() {
        ReceiptService s = service();
        Declaration decl = declare(s, "rev1", "req-1", T0);
        assertEquals("decl-" + "a218e38d319a", decl.id());
        assertEquals(1, decl.version());
        assertEquals("1.0.0", decl.baseline());
        assertEquals(List.of("messages.bulk"), decl.capabilities());
        BuildRecord b = build(s, "rev1", DIGEST_B, true, "req-b1", sec(1));
        assertEquals("bld-a218e38d319a", b.id());
        assertEquals(1, b.version());
        ReceiptResult r1 = s.submitReceipt("team-ci", observation("batch-1", DIGEST_A, 0.7, "1", sec(10)), "req-r1", sec(10));
        ReceiptResult r2 = s.submitReceipt("team-ci", observation("batch-2", DIGEST_B, 0.3, "1", sec(11)), "req-r2", sec(11));
        assertEquals("PARTIAL", r1.status());
        assertEquals("PARTIAL", r2.status());
        EnvironmentReport report = s.report(APP, ENV_TEST, sec(12));
        // 三列事实并列：声明目标、启用构建、集群观测批次
        assertEquals(decl.id(), report.declaration().id());
        assertEquals(b.id(), report.build().id());
        assertEquals(DIGEST_B, report.build().digest());
        assertEquals(2, report.batches().size());
        assertEquals(EnvironmentState.MIXED, report.state());
        assertFalse(report.fullSwitchProven());
        // 两批次不同摘要同时在线：逐批保留摘要、镜像、配置、迁移、观测时间与真实流量占比
        BatchFact one = fact(report, "batch-1");
        BatchFact two = fact(report, "batch-2");
        assertEquals(DIGEST_A, one.digest());
        assertEquals(DIGEST_B, two.digest());
        assertEquals(TrafficMeasure.MEASURED, one.traffic().measure());
        assertEquals(0.7, one.traffic().ratio());
        assertEquals("gateway-access-log", one.traffic().source());
        assertEquals(TrafficMeasure.MEASURED, two.traffic().measure());
        assertEquals(0.3, two.traffic().ratio());
        assertEquals(sec(10), one.observedAt());
        assertEquals(sec(11), two.observedAt());
        assertEquals("registry.local/hh/app@" + DIGEST_A.substring(0, 8), one.image());
        assertEquals("cfg-" + DIGEST_A.substring(0, 8), one.configDigest());
        assertEquals("mig-" + DIGEST_A.substring(0, 8), one.migration());
        assertEquals(1.0, report.measuredTotalRatio());
        assertEquals(2, s.history(APP, ENV_TEST).size());
        assertTrue(report.issues().isEmpty());
    }

    @Test
    void ac01UnmeasurableTrafficIsMarkedUnknownNotFabricated() {
        ReceiptService s = service();
        declare(s, "rev1", "req-1", T0);
        // batch-1 流量无法测得：必须标未知，不补 0、不按 1 处理、不归一化
        Observation unknownTraffic = new Observation(APP, ENV_TEST, "batch-1", DIGEST_A, "img-a", "cfg-a", "mig-a", 3, 3,
                false, null, null, false, "receipt-b1", "k8s-verify", true, sec(10), sec(3600));
        s.submitReceipt("team-ci", unknownTraffic, "req-r1", sec(10));
        s.submitReceipt("team-ci", observation("batch-2", DIGEST_B, 0.4, "1", sec(11)), "req-r2", sec(11));
        EnvironmentReport report = s.report(APP, ENV_TEST, sec(12));
        assertEquals(EnvironmentState.MIXED, report.state());
        BatchFact unknown = fact(report, "batch-1");
        assertEquals(TrafficMeasure.UNKNOWN, unknown.traffic().measure());
        assertNull(unknown.traffic().ratio());
        assertNull(unknown.traffic().source());
        assertTrue(unknown.issues().contains("TRAFFIC_UNKNOWN"));
        assertEquals("PARTIAL", unknown.status());
        assertEquals(TrafficMeasure.MEASURED, fact(report, "batch-2").traffic().measure());
        assertEquals(0.4, fact(report, "batch-2").traffic().ratio());
        // 有批次未知时总占比也标未知，不把 0.4 当总量
        assertNull(report.measuredTotalRatio());
        assertTrue(report.issues().contains("TRAFFIC_UNKNOWN"));
        // 流量越界视为输入错误且零写入
        Observation invalidRatio = new Observation(APP, ENV_TEST, "batch-3", DIGEST_C, "img-c", "cfg-c", "mig-c", 3, 3,
                true, 1.2, "gateway", false, "receipt-b3", "k8s-verify", true, sec(13), sec(3700));
        expect(ErrorCode.INVALID_INPUT, () -> s.submitReceipt("team-ci", invalidRatio, "req-r3", sec(13)));
        assertEquals(2, s.history(APP, ENV_TEST).size());
    }

    @Test
    void ac01HigherBuildVersionDoesNotOverwriteOnlineBatchDetails() {
        ReceiptService s = service();
        declare(s, "rev1", "req-1", T0);
        BuildRecord b1 = build(s, "rev1", DIGEST_A, true, "req-b1", sec(1));
        assertEquals(1, b1.version());
        s.submitReceipt("team-ci", observation("batch-1", DIGEST_A, 0.6, "1", sec(10)), "req-r1", sec(10));
        s.submitReceipt("team-ci", observation("batch-2", DIGEST_B, 0.4, "1", sec(11)), "req-r2", sec(11));
        // 登记更高版本构建（摘要 B）：构建列更新为 v2，但不得以最高版本覆盖仍在线的两批明细
        BuildRecord b2 = build(s, "rev2", DIGEST_B, true, "req-b2", sec(20));
        assertEquals(2, b2.version());
        EnvironmentReport report = s.report(APP, ENV_TEST, sec(21));
        assertEquals(b2.id(), report.build().id());
        assertEquals(DIGEST_B, report.build().digest());
        assertEquals(2, report.build().version());
        assertEquals(EnvironmentState.MIXED, report.state());
        assertEquals(2, report.batches().size());
        assertEquals(DIGEST_A, fact(report, "batch-1").digest());
        assertEquals(0.6, fact(report, "batch-1").traffic().ratio());
        assertEquals(DIGEST_B, fact(report, "batch-2").digest());
        assertEquals(0.4, fact(report, "batch-2").traffic().ratio());
        assertEquals(1.0, report.measuredTotalRatio());
        assertEquals(2, s.history(APP, ENV_TEST).size());
    }

    @Test
    void ac01DisabledBuildDoesNotChangeCurrentRunningVersion() {
        ReceiptService s = service();
        declare(s, "rev1", "req-1", T0);
        BuildRecord active = build(s, "rev1", DIGEST_B, true, "req-b1", sec(1));
        ReceiptResult receipt = s.submitReceipt("team-ci", observation("batch-1", DIGEST_B, 1.0, "1", sec(10)), "req-r1", sec(10));
        assertEquals("VERIFIED", receipt.status());
        EnvironmentReport before = s.report(APP, ENV_TEST, sec(11));
        assertEquals(EnvironmentState.SINGLE, before.state());
        assertTrue(before.fullSwitchProven());
        assertEquals(1.0, before.measuredTotalRatio());
        assertEquals(active.id(), before.build().id());
        // 未启用构建仅留档：当前启用构建列与运行版本都不变
        BuildRecord draft = build(s, "rev2", DIGEST_C, false, "req-b2", sec(20));
        assertEquals(2, draft.version());
        assertFalse(draft.activated());
        EnvironmentReport afterDraft = s.report(APP, ENV_TEST, sec(21));
        assertEquals(active.id(), afterDraft.build().id());
        assertEquals(DIGEST_B, afterDraft.build().digest());
        assertEquals(DIGEST_B, fact(afterDraft, "batch-1").digest());
        assertEquals(EnvironmentState.SINGLE, afterDraft.state());
        assertTrue(afterDraft.fullSwitchProven());
        assertEquals(1, s.history(APP, ENV_TEST).size());
        // 即使新构建启用，也只改变构建列，不改变集群运行版本（直到有新的部署回执佐证）
        BuildRecord enabled = build(s, "rev3", DIGEST_C, true, "req-b3", sec(30));
        assertEquals(3, enabled.version());
        EnvironmentReport afterEnable = s.report(APP, ENV_TEST, sec(31));
        assertEquals(DIGEST_C, afterEnable.build().digest());
        assertEquals(1, afterEnable.batches().size());
        assertEquals(DIGEST_B, fact(afterEnable, "batch-1").digest());
        assertEquals(EnvironmentState.SINGLE, afterEnable.state());
        assertEquals(1, s.history(APP, ENV_TEST).size());
    }

    // ---------- AC02 ----------

    @Test
    void ac02MissingStaleUntrustedReceiptsNeedVerification() {
        ReceiptService s = service();
        declare(s, "rev1", "req-1", T0);
        // 缺失回执（receiptRef 为空）：接收但标需核实
        Observation missing = new Observation(APP, ENV_TEST, "batch-missing", DIGEST_A, "img-a", "cfg-a", "mig-a", 3, 3,
                true, 1.0, "gateway", false, "", "k8s-verify", true, sec(10), sec(3610));
        ReceiptResult rMissing = s.submitReceipt("team-ci", missing, "req-m1", sec(10));
        assertEquals("NEEDS_VERIFICATION", rMissing.status());
        assertTrue(rMissing.issues().contains("MISSING_RECEIPT"));
        EnvironmentReport missingReport = s.report(APP, ENV_TEST, sec(11));
        assertEquals(EnvironmentState.NEEDS_VERIFICATION, missingReport.state());
        assertEquals("NEEDS_VERIFICATION", fact(missingReport, "batch-missing").status());
        assertFalse(missingReport.fullSwitchProven());
        // 过期回执：到期时刻及之后标 STALE_RECEIPT 需核实
        Observation expiring = new Observation(APP, ENV_TEST, "batch-stale", DIGEST_A, "img-a", "cfg-a", "mig-a", 3, 3,
                true, 1.0, "gateway", false, "receipt-stale", "k8s-verify", true, sec(20), sec(100));
        assertEquals("VERIFIED", s.submitReceipt("team-ci", expiring, "req-s1", sec(20)).status());
        ReceiptResult staleAtSubmit = s.submitReceipt("team-ci", new Observation(APP, ENV_TEST, "batch-stale-2", DIGEST_A,
                "img-a", "cfg-a", "mig-a", 3, 3, true, 1.0, "gateway", false, "receipt-stale-2", "k8s-verify", true,
                sec(20), sec(100)), "req-s2", sec(100));
        assertEquals("NEEDS_VERIFICATION", staleAtSubmit.status());
        assertTrue(staleAtSubmit.issues().contains("STALE_RECEIPT"));
        EnvironmentReport staleReport = s.report(APP, ENV_TEST, sec(100));
        assertEquals(EnvironmentState.NEEDS_VERIFICATION, staleReport.state());
        assertEquals("NEEDS_VERIFICATION", fact(staleReport, "batch-stale").status());
        assertTrue(fact(staleReport, "batch-stale").issues().contains("STALE_RECEIPT"));
        // 来源不可信：拒绝信任并标 UNTRUSTED_SOURCE
        Observation untrusted = new Observation(APP, ENV_TEST, "batch-untrusted", DIGEST_B, "img-b", "cfg-b", "mig-b", 3, 3,
                true, 1.0, "gateway", false, "receipt-untrusted", "unverified-source", false, sec(30), sec(3630));
        ReceiptResult rUntrusted = s.submitReceipt("team-ci", untrusted, "req-u1", sec(30));
        assertEquals("NEEDS_VERIFICATION", rUntrusted.status());
        assertTrue(rUntrusted.issues().contains("UNTRUSTED_SOURCE"));
        assertEquals("NEEDS_VERIFICATION", fact(s.report(APP, ENV_TEST, sec(31)), "batch-untrusted").status());
        // 全部为可信新鲜完整且流量 1.0 时，才算全量切换（先隔离到新环境 prod 验证）
        s.declare(new DeclarationCommand(APP, "prod", "rev1", "team1", "1.0.0", List.of("messages.bulk")), "req-p1", T0);
        Observation good = new Observation(APP, "prod", "batch-good", DIGEST_C, "img-c", "cfg-c", "mig-c", 3, 3,
                true, 1.0, "gateway", false, "receipt-good", "k8s-verify", true, sec(40), sec(3640));
        assertEquals("VERIFIED", s.submitReceipt("team-ci", good, "req-g1", sec(40)).status());
        EnvironmentReport goodReport = s.report(APP, "prod", sec(41));
        assertEquals(EnvironmentState.SINGLE, goodReport.state());
        assertTrue(goodReport.fullSwitchProven());
    }

    @Test
    void ac02ConflictingDigestsForSameBatchKeepHistoryAndNeedVerification() {
        ReceiptService s = service();
        declare(s, "rev1", "req-1", T0);
        ReceiptResult first = s.submitReceipt("team-ci", observation("batch-1", DIGEST_A, 0.5, "1", sec(10)), "req-r1", sec(10));
        assertEquals("PARTIAL", first.status());
        // 同一批次再次上报不同摘要：标 DIGEST_CONFLICT 需核实，旧观测保留不被覆盖
        ReceiptResult conflict = s.submitReceipt("team-ci", observation("batch-1", DIGEST_B, 0.5, "2", sec(20)), "req-r2", sec(20));
        assertEquals("NEEDS_VERIFICATION", conflict.status());
        assertTrue(conflict.issues().contains("DIGEST_CONFLICT"));
        assertEquals(2, s.history(APP, ENV_TEST).size());
        assertEquals(DIGEST_A, s.history(APP, ENV_TEST).get(0).digest());
        assertEquals(DIGEST_B, s.history(APP, ENV_TEST).get(1).digest());
        EnvironmentReport report = s.report(APP, ENV_TEST, sec(21));
        assertEquals(EnvironmentState.NEEDS_VERIFICATION, report.state());
        BatchFact conflicted = fact(report, "batch-1");
        assertTrue(conflicted.conflict());
        assertEquals("NEEDS_VERIFICATION", conflicted.status());
        assertEquals(2, conflicted.receiptCount());
        assertTrue(conflicted.issues().contains("DIGEST_CONFLICT"));
        // 后续即便再上报与最新一致的摘要，冲突未澄清前仍需核实
        ReceiptResult after = s.submitReceipt("team-ci", observation("batch-1", DIGEST_B, 0.5, "3", sec(30)), "req-r3", sec(30));
        assertEquals("NEEDS_VERIFICATION", after.status());
        assertTrue(after.issues().contains("DIGEST_CONFLICT"));
        assertTrue(fact(s.report(APP, ENV_TEST, sec(31)), "batch-1").conflict());
        // 同批次摘要一致但镜像/配置/迁移矛盾同样需核实（新批次）
        s.submitReceipt("team-ci", observation("batch-2", DIGEST_C, 0.5, "1", sec(40)), "req-r4", sec(40));
        Observation changedImage = new Observation(APP, ENV_TEST, "batch-2", DIGEST_C, "registry.local/hh/app@tampered",
                "cfg-" + DIGEST_C.substring(0, 8), "mig-" + DIGEST_C.substring(0, 8), 3, 3, true, 0.5, "gateway",
                false, "receipt-b2-2", "k8s-verify", true, sec(50), sec(3700));
        ReceiptResult metadataConflict = s.submitReceipt("team-ci", changedImage, "req-r5", sec(50));
        assertEquals("NEEDS_VERIFICATION", metadataConflict.status());
        assertTrue(metadataConflict.issues().contains("METADATA_CONFLICT"));
    }

    @Test
    void ac02ReplicaCountOrLatestPodAloneCannotProveFullSwitch() {
        ReceiptService s = service();
        declare(s, "rev1", "req-1", T0);
        // 仅副本数量齐整、流量无法测得：只能证明有实例在跑，不能证明全量切换
        Observation replicasOnly = new Observation(APP, ENV_TEST, "batch-1", DIGEST_A, "img-a", "cfg-a", "mig-a", 3, 3,
                false, null, null, false, "receipt-b1", "k8s-verify", true, sec(10), sec(3610));
        ReceiptResult r1 = s.submitReceipt("team-ci", replicasOnly, "req-r1", sec(10));
        assertEquals("PARTIAL", r1.status());
        assertTrue(r1.issues().contains("TRAFFIC_UNKNOWN"));
        EnvironmentReport report = s.report(APP, ENV_TEST, sec(11));
        assertEquals(EnvironmentState.UNKNOWN, report.state());
        assertFalse(report.fullSwitchProven());
        assertTrue(report.issues().contains("FULL_SWITCH_NOT_PROVEN"));
        assertNull(report.measuredTotalRatio());
        // 仅有最新 Pod 证据（即便流量 1.0）：仍不能证明全量切换
        Observation latestPod = new Observation(APP, ENV_TEST, "batch-7", DIGEST_B, "img-b", "cfg-b", "mig-b", 3, 3,
                true, 1.0, "gateway", true, "receipt-b7", "k8s-verify", true, sec(20), sec(3620));
        ReceiptResult r2 = s.submitReceipt("team-ci", latestPod, "req-r2", sec(20));
        assertEquals("PARTIAL", r2.status());
        assertTrue(r2.issues().contains("LATEST_POD_ONLY"));
        EnvironmentReport report2 = s.report(APP, ENV_TEST, sec(21));
        assertEquals(EnvironmentState.MIXED, report2.state());
        assertFalse(report2.fullSwitchProven());
        // 副本不齐（2/3）单批次：部分证据，不证明全量
        ReceiptService single = service();
        single.declare(new DeclarationCommand(APP, "prod", "rev1", "team1", "1.0.0", List.of("messages.bulk")), "req-p1", T0);
        Observation partialReplicas = new Observation(APP, "prod", "batch-1", DIGEST_A, "img-a", "cfg-a", "mig-a", 2, 3,
                true, 1.0, "gateway", false, "receipt-p1", "k8s-verify", true, sec(10), sec(3610));
        ReceiptResult r3 = single.submitReceipt("team-ci", partialReplicas, "req-p2", sec(10));
        assertEquals("PARTIAL", r3.status());
        assertTrue(r3.issues().contains("PARTIAL_REPLICAS"));
        EnvironmentReport revenue = single.report(APP, "prod", sec(11));
        assertEquals(EnvironmentState.UNKNOWN, revenue.state());
        assertFalse(revenue.fullSwitchProven());
        assertTrue(revenue.issues().contains("FULL_SWITCH_NOT_PROVEN"));
    }

    @Test
    void ac02TrafficSharesSumInvalidNeedsVerification() {
        ReceiptService s = service();
        declare(s, "rev1", "req-1", T0);
        s.submitReceipt("team-ci", observation("batch-1", DIGEST_A, 0.8, "1", sec(10)), "req-r1", sec(10));
        s.submitReceipt("team-ci", observation("batch-2", DIGEST_B, 0.5, "1", sec(11)), "req-r2", sec(11));
        EnvironmentReport report = s.report(APP, ENV_TEST, sec(12));
        // 实测占比合计 1.3 越界：需核实，但保留逐批真实测得值不做归一化
        assertEquals(EnvironmentState.NEEDS_VERIFICATION, report.state());
        assertTrue(report.issues().contains("TRAFFIC_SUM_INVALID"));
        assertFalse(report.fullSwitchProven());
        assertEquals(1.3, report.measuredTotalRatio());
        assertEquals(0.8, fact(report, "batch-1").traffic().ratio());
        assertEquals(0.5, fact(report, "batch-2").traffic().ratio());
        assertEquals(2, report.batches().size());
        // 单批次占比 0.5（不足 1.0）：不证明全量切换
        ReceiptService other = service();
        other.declare(new DeclarationCommand(APP, "prod", "rev1", "team1", "1.0.0", List.of("messages.bulk")), "req-p1", T0);
        Observation half = new Observation(APP, "prod", "batch-1", DIGEST_A, "img-a", "cfg-a", "mig-a", 3, 3, true, 0.5,
                "gateway", false, "receipt-p1", "k8s-verify", true, sec(10), sec(3610));
        assertEquals("PARTIAL", other.submitReceipt("team-ci", half, "req-p2", sec(10)).status());
        EnvironmentReport halfReport = other.report(APP, "prod", sec(11));
        assertEquals(EnvironmentState.UNKNOWN, halfReport.state());
        assertFalse(halfReport.fullSwitchProven());
        assertEquals(0.5, halfReport.measuredTotalRatio());
        assertTrue(halfReport.issues().contains("FULL_SWITCH_NOT_PROVEN"));
    }

    @Test
    void ac02UnauthorizedAndInvalidInputsRejectedWithoutWrites() {
        ReceiptService s = service();
        // 无权发布者：声明、构建、回执全部拒绝且零写入
        expect(ErrorCode.UNAUTHORIZED, () -> s.declare(
                new DeclarationCommand(APP, ENV_TEST, "rev1", "intruder", "1.0.0", List.of("messages.bulk")), "req-u1", T0));
        expect(ErrorCode.UNAUTHORIZED, () -> s.registerBuild("intruder", new BuildCommand(APP, ENV_TEST, "rev1", DIGEST_A,
                List.of("message-sdk@1.1.0"), "build-record-u", true), "req-u2", T0));
        expect(ErrorCode.UNAUTHORIZED, () -> s.submitReceipt("intruder", observation("batch-u", DIGEST_A, 1.0, "u", sec(1)), "req-u3", sec(1)));
        assertEquals(0, s.declarations(APP, ENV_TEST).size());
        assertEquals(0, s.builds(APP, ENV_TEST).size());
        assertEquals(0, s.history(APP, ENV_TEST).size());
        EnvironmentReport empty = s.report(APP, ENV_TEST, sec(2));
        assertEquals(EnvironmentState.UNKNOWN, empty.state());
        assertTrue(empty.issues().contains("NO_RECEIPT"));
        assertNull(empty.declaration());
        assertNull(empty.build());
        assertTrue(empty.batches().isEmpty());
        // 输入校验矩阵：非法基线、修订号、摘要、解析对、证据引用、副本、流量、时间窗均拒绝且零写入
        expect(ErrorCode.INVALID_INPUT, () -> s.declare(declarationCommand("rev1", "1.0", List.of("messages.bulk")), "req-i1", T0));
        expect(ErrorCode.INVALID_INPUT, () -> s.declare(declarationCommand("bad revision!", "1.0.0", List.of("messages.bulk")), "req-i2", T0));
        expect(ErrorCode.INVALID_INPUT, () -> s.declare(declarationCommand("rev1", "1.0.0", List.of("bad cap!")), "req-i3", T0));
        expect(ErrorCode.INVALID_INPUT, () -> s.declare(null, "req-i4", T0));
        expect(ErrorCode.INVALID_INPUT, () -> s.declare(declarationCommand("rev1", "1.0.0", List.of("messages.bulk")), "bad req!".replace("!", ""), null));
        expect(ErrorCode.INVALID_INPUT, () -> s.registerBuild("team1", new BuildCommand(APP, ENV_TEST, "rev1", "not-a-digest",
                List.of("message-sdk@1.1.0"), "ev-1", true), "req-i5", T0));
        expect(ErrorCode.INVALID_INPUT, () -> s.registerBuild("team1", new BuildCommand(APP, ENV_TEST, "rev1", DIGEST_A,
                List.of(), "ev-1", true), "req-i6", T0));
        expect(ErrorCode.INVALID_INPUT, () -> s.registerBuild("team1", new BuildCommand(APP, ENV_TEST, "rev1", DIGEST_A,
                List.of("invalid-pair"), "ev-1", true), "req-i7", T0));
        expect(ErrorCode.INVALID_INPUT, () -> s.registerBuild("team1", new BuildCommand(APP, ENV_TEST, "rev1", DIGEST_A,
                List.of("message-sdk@1.1.0"), "", true), "req-i8", T0));
        Observation badReplicas = new Observation(APP, ENV_TEST, "batch-bad", DIGEST_A, "img-a", "cfg-a", "mig-a", 4, 3,
                true, 1.0, "gateway", false, "receipt-bad", "k8s-verify", true, sec(1), sec(3601));
        expect(ErrorCode.INVALID_INPUT, () -> s.submitReceipt("team-ci", badReplicas, "req-i9", sec(1)));
        Observation badWindow = new Observation(APP, ENV_TEST, "batch-bad", DIGEST_A, "img-a", "cfg-a", "mig-a", 3, 3,
                true, 1.0, "gateway", false, "receipt-bad", "k8s-verify", true, sec(10), sec(10));
        expect(ErrorCode.INVALID_INPUT, () -> s.submitReceipt("team-ci", badWindow, "req-i10", sec(10)));
        assertEquals(0, s.declarations(APP, ENV_TEST).size());
        assertEquals(0, s.builds(APP, ENV_TEST).size());
        assertEquals(0, s.history(APP, ENV_TEST).size());
        // 同修订不同内容冲突零写；同修订同内容幂等返回原回执
        Declaration decl = declare(s, "rev1", "req-d1", T0);
        Declaration idem = declare(s, "rev1", "req-d2", sec(1));
        assertEquals(decl.id(), idem.id());
        assertEquals(1, s.declarations(APP, ENV_TEST).size());
        expect(ErrorCode.DECLARATION_CONFLICT, () -> s.declare(declarationCommand("rev1", "2.0.0", List.of("messages.bulk")), "req-d3", sec(2)));
        assertEquals(1, s.declarations(APP, ENV_TEST).size());
        BuildRecord b = build(s, "rev1", DIGEST_B, true, "req-b1", sec(3));
        BuildRecord bIdem = build(s, "rev1", DIGEST_B, true, "req-b2", sec(4));
        assertEquals(b.id(), bIdem.id());
        assertEquals(1, s.builds(APP, ENV_TEST).size());
        expect(ErrorCode.BUILD_CONFLICT, () -> build(s, "rev1", DIGEST_C, true, "req-b3", sec(5)));
        assertEquals(1, s.builds(APP, ENV_TEST).size());
        // 回执请求幂等：同 requestId 重复提交不追加历史
        ReceiptResult first = s.submitReceipt("team-ci", observation("batch-1", DIGEST_B, 1.0, "1", sec(10)), "req-r1", sec(10));
        ReceiptResult replay = s.submitReceipt("team-ci", observation("batch-1", DIGEST_B, 1.0, "1", sec(10)), "req-r1", sec(11));
        assertTrue(replay.idempotent());
        assertEquals(first.id(), replay.id());
        assertEquals(first.version(), replay.version());
        assertEquals(1, s.history(APP, ENV_TEST).size());
        assertEquals(EnvironmentState.SINGLE, s.report(APP, ENV_TEST, sec(12)).state());
        assertNotNull(s.report(APP, ENV_TEST, sec(12)).build());
    }
}
