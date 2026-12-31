package hh.contracts.api;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.contracts.api.VersionContract.ArtifactVersion;
import hh.contracts.api.VersionContract.Batch;
import hh.contracts.api.VersionContract.CapabilityView;
import hh.contracts.api.VersionContract.Decision;
import hh.contracts.api.VersionContract.EnvironmentView;
import hh.contracts.api.VersionContract.ErrorCode;
import hh.contracts.api.VersionContract.EvidenceWindow;
import hh.contracts.api.VersionContract.Kind;
import hh.contracts.api.VersionContract.Observation;
import hh.contracts.api.VersionContract.Policy;
import hh.contracts.api.VersionContract.PolicyStore;
import hh.contracts.api.VersionContract.Receipt;
import hh.contracts.api.VersionContract.RegisterCommand;
import hh.contracts.api.VersionContract.Role;
import hh.contracts.api.VersionContract.TargetBaseline;
import hh.contracts.api.VersionContract.UpgradeState;
import hh.contracts.api.VersionContract.VersionException;
import hh.contracts.application.VersionRegistry;
import hh.contracts.application.VersionRegistry.InMemoryRepository;
import hh.contracts.domain.CompatibilityRule;
import hh.contracts.domain.Upgrade;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.Set;
import java.util.function.Function;
import org.junit.jupiter.api.Test;

/** V01 版本对象与登记契约纯规则/应用服务测试：登记样本、版本目录、环境隔离、幂等/冲突、不可变性与升级/兼容反例。 */
class VersionContractTest {
    private static final Instant NOW = Instant.parse("2026-12-31T00:00:00Z");
    private static final String DIGEST_A = "a".repeat(64);
    private static final String DIGEST_B = "b".repeat(64);
    private static final String DIGEST_C = "c".repeat(64);
    private static final String APP1 = "app-1";
    private static final String APP2 = "app-2";
    private static final Set<String> APPS = Set.of(APP1, APP2);

    private static final class Fixture {
        final InMemoryRepository repo = new InMemoryRepository();
        final VersionRegistry registry;

        Fixture() {
            this((owner, app, env) -> "team1".equals(owner) || "team-ci".equals(owner));
        }

        Fixture(VersionContract.PublisherAuthPort auth) {
            this.registry = VersionRegistry.of(APPS::contains, auth, repo);
        }
    }

    private static Instant sec(long value) {
        return NOW.plusSeconds(value);
    }

    private static String sha256Hex(String text) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
    }

    private static VersionException expect(ErrorCode code, Runnable action) {
        VersionException error = assertThrows(VersionException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static RegisterCommand bound(Kind kind, String name, String semver, String digest, String source,
                                         String appId, String env, Role role) {
        return RegisterCommand.bound(kind, name, semver, digest, source, "team1", appId, env, role);
    }

    private static RegisterCommand capability(Kind kind, String name, String semver, String digest, String appId, String env) {
        return bound(kind, name, semver, digest, "deployment", appId, env, Role.CAPABILITY);
    }

    private static List<String> capabilityNames(EnvironmentView view) {
        List<String> names = new ArrayList<>();
        for (CapabilityView capability : view.capabilities()) {
            names.add(capability.name() + "@" + capability.semver());
        }
        names.sort(String::compareTo);
        return names;
    }

    // ---------- AC01 ----------

    @Test
    void ac01ArtifactRegistrationIsDeterministicAndSameDigestIsIdempotent() throws Exception {
        Fixture f = new Fixture();
        String expectedId = "art-" + sha256Hex("SDK|message-sdk").substring(0, 16);
        // API-070 合成样例：kind, name, semver, digest, source, owner_id → artifact_id, version
        RegisterCommand sample = RegisterCommand.sample();
        Receipt first = f.registry.register(sample, "req-1", NOW);
        assertEquals(expectedId, first.artifactId());
        assertEquals(1, first.version());
        assertEquals("req-1", first.requestId());
        assertFalse(first.idempotent());
        assertEquals("documents", first.source());
        assertEquals("team1", first.ownerId());
        assertEquals(Kind.SDK, first.kind());
        assertEquals("message-sdk", first.name());
        assertEquals("1.0.0", first.semver());
        assertEquals(1, f.repo.versionCount());
        assertEquals(1, f.repo.bindingCount());
        ArtifactVersion stored = f.registry.version(Kind.SDK, "message-sdk", "1.0.0").orElseThrow();
        assertEquals(expectedId, stored.artifactId());
        assertEquals(DIGEST_A, stored.digest());
        assertEquals(1, stored.version());
        assertEquals("documents", stored.source());
        assertEquals("team1", stored.ownerId());
        assertEquals(NOW, stored.registeredAt());
        // 同版本同摘要重复登记：幂等返回原始回执，不新增版本/绑定
        Receipt repeat = f.registry.register(sample, "req-2", sec(60));
        assertTrue(repeat.idempotent());
        assertEquals(1, repeat.version());
        assertEquals("req-1", repeat.requestId());
        assertEquals("documents", repeat.source());
        assertEquals(expectedId, repeat.artifactId());
        assertEquals(1, f.repo.versionCount());
        assertEquals(1, f.repo.bindingCount());
        // 相同版本与摘要但不同来源再次送登记：仍幂等，保留原始来源并记录本次来源追溯
        RegisterCommand replay = RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, "import", "team-ci");
        Receipt replayReceipt = f.registry.register(replay, "req-3", sec(120));
        assertTrue(replayReceipt.idempotent());
        assertEquals("req-1", replayReceipt.requestId());
        assertEquals("documents", replayReceipt.source());
        assertEquals("team1", replayReceipt.ownerId());
        assertEquals(1, f.repo.versionCount());
        // 制品标识由 kind + name 稳定派生，不同类型同名制品互不混淆
        assertNotEquals(expectedId, VersionRegistry.artifactId(Kind.BOM, "message-sdk"));
        assertEquals(expectedId, VersionRegistry.artifactId(Kind.SDK, "message-sdk"));
        // 全部十类制品（Parent、BOM、Starter、SDK、服务、契约、模板、规则、迁移、接入方制品）均可登记
        assertEquals(10, Kind.values().length);
        Set<String> ids = new java.util.HashSet<>();
        for (Kind kind : Kind.values()) {
            Receipt receipt = f.registry.register(RegisterCommand.artifact(kind, "sample-" + kind.name().toLowerCase(),
                    "1.0.0", DIGEST_A, "documents", "team1"), "req-" + kind.name(), sec(130));
            assertEquals(1, receipt.version());
            ids.add(receipt.artifactId());
        }
        assertEquals(10, ids.size());
        assertEquals(11, f.repo.versionCount());
    }

    @Test
    void ac01TwoEnvironmentsQueryTargetBaselineAndCapabilitiesIndependently() {
        Fixture f = new Fixture();
        VersionRegistry r = f.registry;
        // app-1 dev：目标基线 platform-bom 2.0.0；已部署 message-sdk 1.2.0 与 order-service 3.1.0
        Receipt devBase = r.register(bound(Kind.BOM, "platform-bom", "2.0.0", DIGEST_B, "pipeline", APP1, "dev", Role.TARGET_BASELINE), "req-d1", NOW);
        assertFalse(devBase.idempotent());
        r.register(capability(Kind.SDK, "message-sdk", "1.2.0", DIGEST_A, APP1, "dev"), "req-d2", sec(1));
        r.register(capability(Kind.SERVICE, "order-service", "3.1.0", DIGEST_C, APP1, "dev"), "req-d3", sec(2));
        // app-1 prod：目标基线 platform-bom 1.9.0；已部署 message-sdk 1.1.0
        r.register(bound(Kind.BOM, "platform-bom", "1.9.0", DIGEST_A, "pipeline", APP1, "prod", Role.TARGET_BASELINE), "req-p1", sec(3));
        r.register(capability(Kind.SDK, "message-sdk", "1.1.0", DIGEST_C, APP1, "prod"), "req-p2", sec(4));
        EnvironmentView dev = r.environment(APP1, "dev");
        assertEquals(APP1, dev.applicationId());
        assertEquals("dev", dev.environment());
        TargetBaseline devBaseline = dev.targetBaseline();
        assertEquals("platform-bom", devBaseline.name());
        assertEquals("2.0.0", devBaseline.semver());
        assertEquals(1, devBaseline.version());
        assertEquals(Kind.BOM, devBaseline.kind());
        assertEquals(DIGEST_B, devBaseline.digest());
        assertEquals("pipeline", devBaseline.source());
        assertEquals(List.of("message-sdk@1.2.0", "order-service@3.1.0"), capabilityNames(dev));
        EnvironmentView prod = r.environment(APP1, "prod");
        assertEquals("1.9.0", prod.targetBaseline().semver());
        assertEquals("platform-bom", prod.targetBaseline().name());
        assertEquals(List.of("message-sdk@1.1.0"), capabilityNames(prod));
        // 两个环境的目标基线与所用能力互不影响
        r.register(capability(Kind.SDK, "message-sdk", "1.3.0", DIGEST_B, APP1, "prod"), "req-p3", sec(5));
        r.register(bound(Kind.BOM, "platform-bom", "2.1.0", DIGEST_C, "pipeline", APP1, "prod", Role.TARGET_BASELINE), "req-p4", sec(6));
        EnvironmentView prodAfter = r.environment(APP1, "prod");
        assertEquals("2.1.0", prodAfter.targetBaseline().semver());
        assertEquals(3, prodAfter.targetBaseline().version());
        assertEquals(List.of("message-sdk@1.3.0"), capabilityNames(prodAfter));
        assertEquals("2.0.0", r.environment(APP1, "dev").targetBaseline().semver());
        assertEquals(List.of("message-sdk@1.2.0", "order-service@3.1.0"), capabilityNames(r.environment(APP1, "dev")));
        // 其他应用环境为空视图；未知应用查询拒绝
        EnvironmentView app2 = r.environment(APP2, "dev");
        assertNull(app2.targetBaseline());
        assertTrue(app2.capabilities().isEmpty());
        expect(ErrorCode.UNKNOWN_APPLICATION, () -> r.environment("ghost-app", "dev"));
        // 同环境同基线重复登记幂等，不改变基线指向
        Receipt repeat = r.register(bound(Kind.BOM, "platform-bom", "2.0.0", DIGEST_B, "pipeline", APP1, "dev", Role.TARGET_BASELINE), "req-d9", sec(7));
        assertTrue(repeat.idempotent());
        assertEquals(1, repeat.version());
        assertEquals("2.0.0", r.environment(APP1, "dev").targetBaseline().semver());
    }

    @Test
    void ac01NewSemverAllocatesNextVersionAndSourceIsTraceable() {
        Fixture f = new Fixture();
        VersionRegistry r = f.registry;
        Receipt v1 = r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, "documents", "team1"), "req-1", NOW);
        Receipt v2 = r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.1.0", DIGEST_B, "pipeline", "team-ci"), "req-2", sec(1));
        Receipt v3 = r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "2.0.0", DIGEST_C, "import", "team1"), "req-3", sec(2));
        assertEquals(v1.artifactId(), v2.artifactId());
        assertEquals(v1.artifactId(), v3.artifactId());
        assertEquals(List.of(1, 2, 3), List.of(v1.version(), v2.version(), v3.version()));
        assertEquals("pipeline", v2.source());
        assertEquals("team-ci", v2.ownerId());
        assertEquals("import", v3.source());
        // 版本目录可逐版本回溯：旧版本保持原摘要、来源与分配版本
        ArtifactVersion first = r.version(Kind.SDK, "message-sdk", "1.0.0").orElseThrow();
        ArtifactVersion second = r.version(Kind.SDK, "message-sdk", "1.1.0").orElseThrow();
        assertEquals(DIGEST_A, first.digest());
        assertEquals("documents", first.source());
        assertEquals(1, first.version());
        assertEquals(2, second.version());
        assertEquals("pipeline", second.source());
        assertEquals(3, f.repo.versionCount());
        // 旧版本重复登记同摘要幂等，不覆盖也不重新编号
        Receipt replay = r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, "import", "team-ci"), "req-4", sec(3));
        assertTrue(replay.idempotent());
        assertEquals(1, replay.version());
        assertEquals("documents", replay.source());
        assertEquals("documents", r.version(Kind.SDK, "message-sdk", "1.0.0").orElseThrow().source());
        assertEquals(3, f.repo.versionCount());
    }

    // ---------- AC02 ----------

    @Test
    void ac02SameVersionDifferentDigestIsBlockedWithoutWrites() {
        Fixture f = new Fixture();
        VersionRegistry r = f.registry;
        r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, "documents", "team1"), "req-1", NOW);
        int versions = f.repo.versionCount();
        int bindings = f.repo.bindingCount();
        // 同版本不同摘要：阻断且零写入
        expect(ErrorCode.DIGEST_CONFLICT, () -> r.register(
                RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.0.0", DIGEST_B, "pipeline", "team-ci"), "req-2", sec(1)));
        assertEquals(versions, f.repo.versionCount());
        assertEquals(bindings, f.repo.bindingCount());
        assertEquals(DIGEST_A, r.version(Kind.SDK, "message-sdk", "1.0.0").orElseThrow().digest());
        // 应用环境绑定同样受不可变约束
        r.register(bound(Kind.BOM, "platform-bom", "1.0.0", DIGEST_A, "pipeline", APP1, "dev", Role.TARGET_BASELINE), "req-3", sec(2));
        int afterBaseline = f.repo.versionCount();
        expect(ErrorCode.DIGEST_CONFLICT, () -> r.register(
                bound(Kind.BOM, "platform-bom", "1.0.0", DIGEST_B, "pipeline", APP1, "dev", Role.TARGET_BASELINE), "req-4", sec(3)));
        assertEquals(afterBaseline, f.repo.versionCount());
        assertEquals("platform-bom", r.environment(APP1, "dev").targetBaseline().name());
        assertEquals(DIGEST_A, r.environment(APP1, "dev").targetBaseline().digest());
        // 已存在版本在同摘要下绑定到新环境：复用版本号、新增绑定；再次重复则幂等
        Receipt prodCap = r.register(capability(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, APP1, "prod"), "req-5", sec(4));
        assertFalse(prodCap.idempotent());
        assertEquals(1, prodCap.version());
        assertEquals(List.of("message-sdk@1.0.0"), capabilityNames(r.environment(APP1, "prod")));
        int afterCap = f.repo.bindingCount();
        Receipt again = r.register(capability(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, APP1, "prod"), "req-6", sec(5));
        assertTrue(again.idempotent());
        assertEquals(afterCap, f.repo.bindingCount());
        assertEquals(afterBaseline, f.repo.versionCount());
    }

    @Test
    void ac02UnknownApplicationAndUnauthorizedPublisherRejectedWithoutWrites() {
        Fixture f = new Fixture();
        VersionRegistry r = f.registry;
        // 未知应用标识：目标基线与能力登记均拒绝且零写入
        expect(ErrorCode.UNKNOWN_APPLICATION, () -> r.register(
                bound(Kind.BOM, "platform-bom", "1.0.0", DIGEST_A, "pipeline", "ghost-app", "dev", Role.TARGET_BASELINE), "req-1", NOW));
        expect(ErrorCode.UNKNOWN_APPLICATION, () -> r.register(
                capability(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, "ghost-app", "dev"), "req-2", NOW));
        assertEquals(0, f.repo.versionCount());
        assertEquals(0, f.repo.bindingCount());
        assertEquals(0, f.repo.capabilityCount());
        // 无权登记：非授权发布者拒绝且零写入（全局与绑定登记皆然）
        RegisterCommand intruder = new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, "documents",
                "intruder", null, null, Role.ARTIFACT, false);
        expect(ErrorCode.UNAUTHORIZED, () -> r.register(intruder, "req-3", NOW));
        RegisterCommand unauthorizedCap = new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, "deployment",
                "intruder", APP1, "dev", Role.CAPABILITY, false);
        expect(ErrorCode.UNAUTHORIZED, () -> r.register(unauthorizedCap, "req-4", NOW));
        assertEquals(0, f.repo.versionCount());
        assertEquals(0, f.repo.bindingCount());
        // 权限校验先于应用存在性校验（不泄露应用是否存在）
        expect(ErrorCode.UNAUTHORIZED, () -> r.register(new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A,
                "deployment", "intruder", "ghost-app", "dev", Role.CAPABILITY, false), "req-5", NOW));
        // 权限按环境细化：仅 dev 授权时 prod 登记拒绝且零写入
        Fixture scoped = new Fixture((owner, app, env) -> "team1".equals(owner) && "dev".equals(env));
        Receipt devOk = scoped.registry.register(capability(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, APP1, "dev"), "req-6", NOW);
        assertEquals(1, devOk.version());
        expect(ErrorCode.UNAUTHORIZED, () -> scoped.registry.register(
                capability(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, APP1, "prod"), "req-7", sec(1)));
        assertNull(scoped.registry.environment(APP1, "prod").capabilities().stream().findFirst().orElse(null));
        assertEquals(1, scoped.registry.environment(APP1, "dev").capabilities().size());
    }

    @Test
    void ac02BomRecommendationCannotBeRegisteredAsDeployedCapability() {
        Fixture f = new Fixture();
        VersionRegistry r = f.registry;
        // BOM 作为全局声明制品可登记
        Receipt bom = r.register(RegisterCommand.artifact(Kind.BOM, "platform-bom", "1.0.0", DIGEST_A, "documents", "team1"), "req-1", NOW);
        assertEquals(1, bom.version());
        // BOM 作为应用环境目标基线（声明）允许，但不进入已部署能力
        r.register(bound(Kind.BOM, "platform-bom", "2.0.0", DIGEST_B, "pipeline", APP1, "dev", Role.TARGET_BASELINE), "req-2", sec(1));
        EnvironmentView view = r.environment(APP1, "dev");
        assertEquals("2.0.0", view.targetBaseline().semver());
        assertTrue(view.capabilities().isEmpty());
        int versions = f.repo.versionCount();
        // BOM 当已部署能力登记：拒绝且零写入
        expect(ErrorCode.BOM_RECOMMENDATION_ONLY, () -> r.register(
                capability(Kind.BOM, "platform-bom", "2.0.0", DIGEST_B, APP1, "dev"), "req-3", sec(2)));
        // 推荐值标记为 true 的 SDK：即使类型可部署也拒绝
        expect(ErrorCode.BOM_RECOMMENDATION_ONLY, () -> r.register(new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0",
                DIGEST_A, "deployment", "team1", APP1, "dev", Role.CAPABILITY, true), "req-4", sec(3)));
        // 来源为 bom-recommendation 的登记同样拒绝
        expect(ErrorCode.BOM_RECOMMENDATION_ONLY, () -> r.register(new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0",
                DIGEST_A, "bom-recommendation", "team1", APP1, "dev", Role.CAPABILITY, false), "req-5", sec(4)));
        // 非可部署类型（Parent/Template/Rule）不得作为已部署能力
        for (Kind kind : List.of(Kind.PARENT, Kind.TEMPLATE, Kind.RULE)) {
            expect(ErrorCode.INVALID_INPUT, () -> r.register(
                    capability(kind, "decl-" + kind.name().toLowerCase(), "1.0.0", DIGEST_A, APP1, "dev"), "req-6", sec(5)));
        }
        assertEquals(versions, f.repo.versionCount());
        assertEquals(0, f.repo.capabilityCount());
        assertTrue(r.environment(APP1, "dev").capabilities().isEmpty());
        // 可部署 SDK 登记为已部署能力成功，且能力列表中绝不出现 BOM
        Receipt sdk = r.register(capability(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A, APP1, "dev"), "req-7", sec(6));
        assertFalse(sdk.idempotent());
        assertEquals(List.of("message-sdk@1.0.0"), capabilityNames(r.environment(APP1, "dev")));
        assertTrue(r.environment(APP1, "dev").capabilities().stream().noneMatch(c -> c.kind() == Kind.BOM));
    }

    @Test
    void ac02InvalidInputsRejectedAndOldVersionNeverOverwritten() {
        Fixture f = new Fixture();
        VersionRegistry r = f.registry;
        // 输入校验拒绝矩阵：全部零写入
        expect(ErrorCode.INVALID_INPUT, () -> r.register(null, "req-1", NOW));
        expect(ErrorCode.INVALID_INPUT, () -> r.register(RegisterCommand.sample(), "", NOW));
        expect(ErrorCode.INVALID_INPUT, () -> r.register(RegisterCommand.sample(), "req-1", null));
        for (String bad : List.of("1.0", "v1.0.0", "01.2.3", "1.0.0.0", "1.0.0-", "")) {
            expect(ErrorCode.INVALID_INPUT, () -> r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", bad, DIGEST_A,
                    "documents", "team1"), "req-bad", NOW));
        }
        for (String bad : List.of("", "abc", "A".repeat(64), "g".repeat(64), "a".repeat(63), "a".repeat(65))) {
            expect(ErrorCode.INVALID_INPUT, () -> r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.0.0", bad,
                    "documents", "team1"), "req-bad", NOW));
        }
        for (String bad : List.of("", "Message-SDK", "-bad", "bad name", "a".repeat(64))) {
            expect(ErrorCode.INVALID_INPUT, () -> r.register(RegisterCommand.artifact(Kind.SDK, bad, "1.0.0", DIGEST_A,
                    "documents", "team1"), "req-bad", NOW));
        }
        for (String bad : List.of("", "Docs!", "UPPER", "bom recommendation")) {
            expect(ErrorCode.INVALID_INPUT, () -> r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A,
                    bad, "team1"), "req-bad", NOW));
        }
        expect(ErrorCode.INVALID_INPUT, () -> r.register(new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A,
                "documents", "team1", APP1, null, Role.ARTIFACT, false), "req-bad", NOW));
        expect(ErrorCode.INVALID_INPUT, () -> r.register(new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A,
                "documents", "team1", APP1, "dev", Role.ARTIFACT, false), "req-bad", NOW));
        expect(ErrorCode.INVALID_INPUT, () -> r.register(new RegisterCommand(Kind.BOM, "platform-bom", "1.0.0", DIGEST_A,
                "pipeline", "team1", null, null, Role.TARGET_BASELINE, false), "req-bad", NOW));
        expect(ErrorCode.INVALID_INPUT, () -> r.register(new RegisterCommand(null, "message-sdk", "1.0.0", DIGEST_A,
                "documents", "team1", null, null, Role.ARTIFACT, false), "req-bad", NOW));
        expect(ErrorCode.INVALID_INPUT, () -> r.register(new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0", DIGEST_A,
                "documents", "team1", null, null, null, false), "req-bad", NOW));
        assertEquals(0, f.repo.versionCount());
        assertEquals(0, f.repo.bindingCount());
        // 旧版本不得覆盖：先登记 2.0.0(v1)，再登记 1.0.0(v2) 为追加新版本而非覆盖
        Receipt newer = r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "2.0.0", DIGEST_A, "pipeline", "team1"), "req-1", NOW);
        Receipt older = r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "1.0.0", DIGEST_B, "documents", "team1"), "req-2", sec(1));
        assertEquals(1, newer.version());
        assertEquals(2, older.version());
        assertEquals(2, f.repo.versionCount());
        // 已存在的 2.0.0 仍绑定 DIGEST_A；换摘要被阻断；同摘要幂等
        expect(ErrorCode.DIGEST_CONFLICT, () -> r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "2.0.0", DIGEST_C,
                "import", "team1"), "req-3", sec(2)));
        Receipt idem = r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "2.0.0", DIGEST_A, "import", "team1"), "req-4", sec(3));
        assertTrue(idem.idempotent());
        assertEquals(1, idem.version());
        assertEquals("pipeline", idem.source());
        assertEquals(DIGEST_A, r.version(Kind.SDK, "message-sdk", "2.0.0").orElseThrow().digest());
        assertEquals(DIGEST_B, r.version(Kind.SDK, "message-sdk", "1.0.0").orElseThrow().digest());
        // 追加更早版本号亦只追加不覆盖
        Receipt earliest = r.register(RegisterCommand.artifact(Kind.SDK, "message-sdk", "0.9.0", DIGEST_C, "import", "team1"), "req-5", sec(4));
        assertEquals(3, earliest.version());
        assertEquals(3, f.repo.versionCount());
        assertEquals(1, r.version(Kind.SDK, "message-sdk", "2.0.0").orElseThrow().version());
    }

    @Test
    void ac02UpgradeObserveSeparatesDeclarationObservationAndRollbackReopens() {
        Upgrade upgrade = new Upgrade("art-x", "2.0.0");
        assertEquals(UpgradeState.OPEN, upgrade.state());
        EvidenceWindow window = new EvidenceWindow(sec(-60), sec(600));
        List<Observation> good = List.of(new Observation("art-x", "2.0.0", false, true, "ev-1"),
                new Observation("art-x", "2.0.0", false, true, "ev-2"));
        // 混合声明与观测的批次不关单：拒绝且状态保持 OPEN
        expect(ErrorCode.EVIDENCE_MIXED, () -> upgrade.observe(new Batch("b-mix", "art-x", "2.0.0", true, window, good), true, NOW));
        assertEquals(UpgradeState.OPEN, upgrade.state());
        assertNull(upgrade.lastBatchId());
        // 未验证批次、空观测、存在未验证观测均不关单
        assertEquals(UpgradeState.OPEN, upgrade.observe(new Batch("b-unverified", "art-x", "2.0.0", false, window, good), false, NOW));
        assertEquals(UpgradeState.OPEN, upgrade.observe(new Batch("b-empty", "art-x", "2.0.0", false, window, List.of()), true, NOW));
        List<Observation> partial = List.of(new Observation("art-x", "2.0.0", false, true, "ev-1"),
                new Observation("art-x", "2.0.0", false, false, "ev-2"));
        assertEquals(UpgradeState.OPEN, upgrade.observe(new Batch("b-partial", "art-x", "2.0.0", false, window, partial), true, NOW));
        // 证据窗口之外不放行、不改状态
        assertEquals(UpgradeState.OPEN, upgrade.observe(new Batch("b-stale", "art-x", "2.0.0", false, window, good), true, sec(601)));
        assertEquals(UpgradeState.OPEN, upgrade.state());
        // 同候选版本/主体不匹配的批次拒绝且状态不变
        expect(ErrorCode.INVALID_INPUT, () -> upgrade.observe(new Batch("b-wrong", "art-y", "2.0.0", false, window, good), true, NOW));
        expect(ErrorCode.INVALID_INPUT, () -> upgrade.observe(new Batch("b-wrong2", "art-x", "1.0.0", false, window, good), true, NOW));
        // 窗口内全部已验证且无回退：关单
        assertEquals(UpgradeState.COMPLETED, upgrade.observe(new Batch("b-good", "art-x", "2.0.0", false, window, good), true, NOW));
        assertEquals("b-good", upgrade.lastBatchId());
        // 回退观测必重开
        List<Observation> rollback = List.of(new Observation("art-x", "2.0.0", true, true, "ev-rb"));
        assertEquals(UpgradeState.REOPENED, upgrade.observe(new Batch("b-rb", "art-x", "2.0.0", false, window, rollback), true, sec(10)));
        assertEquals("b-rb", upgrade.lastBatchId());
        // 重开后再次全部验证通过才可重新关单
        assertEquals(UpgradeState.COMPLETED, upgrade.observe(new Batch("b-good2", "art-x", "2.0.0", false, window, good), true, sec(20)));
    }

    @Test
    void ac02CompatibilityRuleDeniesExpiredUnknownAndExplicitDenyPolicies() {
        Policy allow = new Policy("p-allow", "art-x", "2.0.0", true, sec(-100), sec(100));
        Policy deny = new Policy("p-deny", "art-x", "2.0.0", false, sec(-100), sec(100));
        // 有效期内允许
        assertEquals(Decision.ALLOW, CompatibilityRule.evaluate("art-x", "2.0.0", NOW, clock -> List.of(allow)));
        // 过期策略不放行：即便存储层误返回过期策略，到期时刻及之后一律 DENY
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", sec(100), clock -> List.of(allow)));
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", sec(101), clock -> List.of(allow)));
        // 尚未生效策略不放行
        Policy future = new Policy("p-future", "art-x", "2.0.0", true, sec(50), sec(500));
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", NOW, clock -> List.of(future)));
        assertEquals(Decision.ALLOW, CompatibilityRule.evaluate("art-x", "2.0.0", sec(50), clock -> List.of(future)));
        // 未知候选版本、未知制品、空策略、策略存储异常均不放行
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "3.0.0", NOW, clock -> List.of(allow)));
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-unknown", "2.0.0", NOW, clock -> List.of(allow)));
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", NOW, clock -> List.of()));
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", NOW, clock -> null));
        PolicyStore throwing = clock -> {
            throw new IllegalStateException("policy store down");
        };
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", NOW, throwing));
        // 显式拒绝优先于允许
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", NOW, clock -> List.of(allow, deny)));
        // 正常按时间过滤的策略存储：过期后不再返回策略 → DENY
        PolicyStore timeFiltered = clock -> List.of(allow).stream().filter(p -> clock.isBefore(p.expiresAt())).toList();
        assertEquals(Decision.ALLOW, CompatibilityRule.evaluate("art-x", "2.0.0", sec(99), timeFiltered));
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", sec(100), timeFiltered));
        // 缺少必需参数一律拒绝
        assertEquals(Decision.DENY, CompatibilityRule.evaluate(null, "2.0.0", NOW, clock -> List.of(allow)));
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", null, clock -> List.of(allow)));
        assertEquals(Decision.DENY, CompatibilityRule.evaluate("art-x", "2.0.0", NOW, null));
    }
}
