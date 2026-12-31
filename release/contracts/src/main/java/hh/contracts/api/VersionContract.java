package hh.contracts.api;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.Set;

/**
 * V01 版本中心公共契约（BC-015 / API-070 / DB-050）：版本对象、登记命令与回执、应用环境基线查询，
 * 以及升级观测与兼容性策略只读端口。声明（目标/推荐）与观测（已部署）分离，未知不放行，混合不关单。
 */
public final class VersionContract {
    private VersionContract() {
    }

    /** 制品类型：父版、BOM、Starter、SDK、服务、契约、模板、规则、数据库迁移、接入方制品。 */
    public enum Kind {
        PARENT, BOM, STARTER, SDK, SERVICE, CONTRACT, TEMPLATE, RULE, MIGRATION, ADOPTER_ARTIFACT
    }

    /** 登记角色：全局制品版本、应用环境目标基线（声明）、应用环境所用能力（已部署观测）。 */
    public enum Role {
        ARTIFACT, TARGET_BASELINE, CAPABILITY
    }

    /** 可作为应用环境“所用能力（已部署）”登记的制品类型；BOM 等声明型制品不在此列。 */
    public static final Set<Kind> DEPLOYABLE_KINDS = Set.of(Kind.SDK, Kind.SERVICE, Kind.CONTRACT,
            Kind.MIGRATION, Kind.STARTER, Kind.ADOPTER_ARTIFACT);

    /** 契约稳定错误码：拒绝矩阵与测试断言复用。 */
    public enum ErrorCode {
        INVALID_INPUT, UNAUTHORIZED, UNKNOWN_APPLICATION, DIGEST_CONFLICT, BOM_RECOMMENDATION_ONLY,
        EVIDENCE_MIXED, POLICY_UNKNOWN
    }

    public static final class VersionException extends RuntimeException {
        private final ErrorCode errorCode;

        public VersionException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** API-070 POST /v1/registry 命令：kind, name, semver, digest, source, owner_id 及可选应用环境绑定。 */
    public record RegisterCommand(Kind kind, String name, String semver, String digest, String source, String ownerId,
                                  String applicationId, String environment, Role role, boolean bomRecommendation) {
        /** 规范样例（API-070 合成请求）：全局 SDK 制品登记。 */
        public static RegisterCommand sample() {
            return new RegisterCommand(Kind.SDK, "message-sdk", "1.0.0",
                    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "documents", "team1",
                    null, null, Role.ARTIFACT, false);
        }

        /** 全局制品登记便捷工厂。 */
        public static RegisterCommand artifact(Kind kind, String name, String semver, String digest, String source,
                                               String ownerId) {
            return new RegisterCommand(kind, name, semver, digest, source, ownerId, null, null, Role.ARTIFACT, false);
        }

        /** 应用环境声明/观测便捷工厂（CAPABILITY 时即“已部署/所用能力”）。 */
        public static RegisterCommand bound(Kind kind, String name, String semver, String digest, String source,
                                            String ownerId, String applicationId, String environment, Role role) {
            return new RegisterCommand(kind, name, semver, digest, source, ownerId, applicationId, environment, role, false);
        }
    }

    /** 登记回执：artifact_id 与版本号稳定；重复登记同版本同摘要幂等并保留原始来源。 */
    public record Receipt(String artifactId, int version, String requestId, boolean idempotent, Kind kind, String name,
                          String semver, String source, String ownerId) {
    }

    /** 制品版本目录条目（不可变）。 */
    public record ArtifactVersion(String artifactId, Kind kind, String name, String semver, String digest, int version,
                                  String source, String ownerId, String requestId, Instant registeredAt) {
    }

    /** 应用环境目标基线（声明值，按环境分别记录）。 */
    public record TargetBaseline(String artifactId, Kind kind, String name, String semver, String digest, int version,
                                 String source, String ownerId) {
    }

    /** 应用环境所用能力（已部署观测值，不含 BOM 推荐值）。 */
    public record CapabilityView(String artifactId, Kind kind, String name, String semver, String digest, int version) {
    }

    /** 同应用某环境视图：目标基线 + 所用能力。 */
    public record EnvironmentView(String applicationId, String environment, TargetBaseline targetBaseline,
                                  List<CapabilityView> capabilities) {
    }

    /** 应用目录端口：未知应用标识拒绝登记。 */
    public interface ApplicationDirectoryPort {
        boolean exists(String applicationId);
    }

    /** 发布集成权限端口：仅授权发布者可登记。 */
    public interface PublisherAuthPort {
        boolean canRegister(String ownerId, String applicationId, String environment);
    }

    /** 版本目录仓储端口：本卡由内存实现支撑，后续可替换为 PostgreSQL 适配器。 */
    public interface RegistryRepository {
        Optional<ArtifactVersion> findVersion(String artifactId, String semver);

        int nextVersion(String artifactId);

        void saveVersion(ArtifactVersion version);

        boolean bindingExists(String artifactId, String semver, Role role, String applicationId, String environment);

        void saveBinding(String artifactId, String semver, Role role, String applicationId, String environment,
                         String requestId, String source, String ownerId);

        void setTargetBaseline(String applicationId, String environment, TargetBaseline baseline);

        TargetBaseline targetBaseline(String applicationId, String environment);

        void putCapability(String applicationId, String environment, CapabilityView capability);

        List<CapabilityView> capabilities(String applicationId, String environment);
    }

    // ---------- BC-015 升级观测与兼容性规则（声明与观测分离、未知不放行） ----------

    /** 观测值：某候选版本的已部署/证据记录；rollback 表示发生回退。 */
    public record Observation(String artifactId, String semver, boolean rollback, boolean verified, String evidenceRef) {
    }

    /** 证据窗口：批次观测只在时间窗内有效。 */
    public record EvidenceWindow(Instant from, Instant to) {
        public boolean contains(Instant at) {
            return at != null && from != null && to != null && !at.isBefore(from) && !at.isAfter(to);
        }
    }

    /** 观测批次：声明与观测混合的批次不关单。 */
    public record Batch(String batchId, String artifactId, String candidateSemver, boolean mixedDeclarations,
                        EvidenceWindow window, List<Observation> observations) {
    }

    public enum UpgradeState {
        OPEN, COMPLETED, REOPENED
    }

    /** 观测读取端口：按批次读取已验证观测。 */
    public interface ObservationReader {
        List<Observation> byBatch(String batchId);
    }

    /** 兼容性策略：有效期内针对指定制品/候选版本的放行或拒绝规则。 */
    public record Policy(String policyId, String artifactId, String candidateSemver, boolean allow,
                         Instant effectiveFrom, Instant expiresAt) {
    }

    /** 策略读取端口：只读返回 clock 时点有效策略。 */
    public interface PolicyStore {
        List<Policy> validAt(Instant clock);
    }

    public enum Decision {
        ALLOW, DENY
    }
}
