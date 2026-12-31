package hh.contracts.application;

import static hh.contracts.api.VersionContract.DEPLOYABLE_KINDS;
import hh.contracts.api.VersionContract.ApplicationDirectoryPort;
import hh.contracts.api.VersionContract.ArtifactVersion;
import hh.contracts.api.VersionContract.CapabilityView;
import hh.contracts.api.VersionContract.EnvironmentView;
import hh.contracts.api.VersionContract.ErrorCode;
import hh.contracts.api.VersionContract.Kind;
import hh.contracts.api.VersionContract.PublisherAuthPort;
import hh.contracts.api.VersionContract.Receipt;
import hh.contracts.api.VersionContract.RegisterCommand;
import hh.contracts.api.VersionContract.RegistryRepository;
import hh.contracts.api.VersionContract.Role;
import hh.contracts.api.VersionContract.TargetBaseline;
import hh.contracts.api.VersionContract.VersionException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Pattern;

/**
 * BC-015 版本登记应用服务（API-070 POST /v1/registry 及环境视图查询）。
 * 用应用稳定标识派生 artifact_id，不复制应用表；同版本同摘要幂等、异摘要阻断；
 * 声明（目标基线）与观测（所用能力）分离，BOM 推荐值不得登记为已部署能力。
 */
public final class VersionRegistry {
    private static final Pattern NAME = Pattern.compile("^[a-z][a-z0-9._-]{0,62}$");
    private static final Pattern SEMVER = Pattern.compile(
            "^(0|[1-9]\\d*)\\.(0|[1-9]\\d*)\\.(0|[1-9]\\d*)(-[0-9A-Za-z.-]+)?(\\+[0-9A-Za-z.-]+)?$");
    private static final Pattern DIGEST = Pattern.compile("^[a-f0-9]{64}$");
    private static final Pattern TOKEN = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,63}$");

    private final ApplicationDirectoryPort directory;
    private final PublisherAuthPort auth;
    private final RegistryRepository repository;

    private VersionRegistry(ApplicationDirectoryPort directory, PublisherAuthPort auth, RegistryRepository repository) {
        this.directory = directory;
        this.auth = auth;
        this.repository = repository;
    }

    public static VersionRegistry of(ApplicationDirectoryPort directory, PublisherAuthPort auth,
                                     RegistryRepository repository) {
        if (directory == null || auth == null || repository == null) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "ports required");
        }
        return new VersionRegistry(directory, auth, repository);
    }

    /** 稳定制品标识：由 kind 与 name 确定性派生（kind|name → art-<sha256 前 16 位>）。 */
    public static String artifactId(Kind kind, String name) {
        if (kind == null || name == null) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "kind and name required");
        }
        return "art-" + sha256Hex(kind.name() + "|" + name).substring(0, 16);
    }

    /** 登记命令入口：按“输入校验 → 权限 → 应用存在 → 声明/观测规则 → 幂等/冲突”顺序执行，任何拒绝零写入。 */
    public Receipt register(RegisterCommand cmd, String requestId, Instant now) {
        validate(cmd, requestId, now);
        Role role = cmd.role();
        // 仅授权发布者可登记（发布集成权限），拒绝不降级
        if (!auth.canRegister(cmd.ownerId(), cmd.applicationId(), cmd.environment())) {
            throw new VersionException(ErrorCode.UNAUTHORIZED, "publisher not authorized");
        }
        // 应用环境绑定登记需应用已在目录中存在
        if (role != Role.ARTIFACT && !directory.exists(cmd.applicationId())) {
            throw new VersionException(ErrorCode.UNKNOWN_APPLICATION, "application not found");
        }
        // BOM 推荐值只能作为推荐声明，不得当已部署版本或发布版本登记
        if (cmd.bomRecommendation() || "bom-recommendation".equals(cmd.source())) {
            throw new VersionException(ErrorCode.BOM_RECOMMENDATION_ONLY, "BOM recommendation is not a deployed version");
        }
        if (role == Role.CAPABILITY) {
            if (cmd.kind() == Kind.BOM) {
                throw new VersionException(ErrorCode.BOM_RECOMMENDATION_ONLY, "BOM cannot be a deployed capability");
            }
            if (!DEPLOYABLE_KINDS.contains(cmd.kind())) {
                throw new VersionException(ErrorCode.INVALID_INPUT, "kind cannot be registered as deployed capability");
            }
        }
        String artifactId = artifactId(cmd.kind(), cmd.name());
        Optional<ArtifactVersion> existing = repository.findVersion(artifactId, cmd.semver());
        if (existing.isPresent()) {
            ArtifactVersion version = existing.get();
            if (!version.digest().equals(cmd.digest())) {
                // 同版本不同摘要：不可变阻断，零写入
                throw new VersionException(ErrorCode.DIGEST_CONFLICT, "same version with different digest");
            }
            boolean bindingExisted = repository.bindingExists(artifactId, cmd.semver(), role,
                    cmd.applicationId(), cmd.environment());
            if (bindingExisted) {
                // 同版本同摘要同绑定重复登记：幂等返回原始回执，不新增版本或绑定
                RepositoryRecorder.trace(artifactId, cmd.semver(), version.source(), version.ownerId(), cmd.source(), cmd.ownerId());
                return new Receipt(artifactId, version.version(), version.requestId(), true, version.kind(), version.name(),
                        version.semver(), version.source(), version.ownerId());
            }
            applyBinding(version, role, cmd.applicationId(), cmd.environment());
            repository.saveBinding(artifactId, cmd.semver(), role, cmd.applicationId(), cmd.environment(), requestId,
                    version.source(), version.ownerId());
            return new Receipt(artifactId, version.version(), requestId, false, version.kind(), version.name(),
                    version.semver(), version.source(), version.ownerId());
        }
        int next = repository.nextVersion(artifactId);
        ArtifactVersion created = new ArtifactVersion(artifactId, cmd.kind(), cmd.name(), cmd.semver(), cmd.digest(),
                next, cmd.source(), cmd.ownerId(), requestId, now);
        repository.saveVersion(created);
        applyBinding(created, role, cmd.applicationId(), cmd.environment());
        repository.saveBinding(artifactId, cmd.semver(), role, cmd.applicationId(), cmd.environment(), requestId,
                cmd.source(), cmd.ownerId());
        return new Receipt(artifactId, next, requestId, false, cmd.kind(), cmd.name(), cmd.semver(), cmd.source(),
                cmd.ownerId());
    }

    /** 查询应用某环境的目标基线与所用能力；同应用不同环境互相隔离。未知应用拒绝。 */
    public EnvironmentView environment(String applicationId, String environment) {
        if (!safe(applicationId) || !safe(environment)) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "application and environment required");
        }
        if (!directory.exists(applicationId)) {
            throw new VersionException(ErrorCode.UNKNOWN_APPLICATION, "application not found");
        }
        return new EnvironmentView(applicationId, environment, repository.targetBaseline(applicationId, environment),
                List.copyOf(repository.capabilities(applicationId, environment)));
    }

    public Optional<ArtifactVersion> version(Kind kind, String name, String semver) {
        if (kind == null || !safe(name) || semver == null || !SEMVER.matcher(semver).matches()) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "invalid version key");
        }
        return repository.findVersion(artifactId(kind, name), semver);
    }

    private void applyBinding(ArtifactVersion version, Role role, String applicationId, String environment) {
        if (role == Role.TARGET_BASELINE) {
            repository.setTargetBaseline(applicationId, environment, new TargetBaseline(version.artifactId(),
                    version.kind(), version.name(), version.semver(), version.digest(), version.version(),
                    version.source(), version.ownerId()));
        } else if (role == Role.CAPABILITY) {
            repository.putCapability(applicationId, environment, new CapabilityView(version.artifactId(),
                    version.kind(), version.name(), version.semver(), version.digest(), version.version()));
        }
    }

    private static void validate(RegisterCommand cmd, String requestId, Instant now) {
        if (cmd == null || cmd.kind() == null || cmd.role() == null || now == null || !safe(requestId)) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "missing required field");
        }
        if (!safe(cmd.name()) || !NAME.matcher(cmd.name()).matches()) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "invalid artifact name");
        }
        if (cmd.semver() == null || !SEMVER.matcher(cmd.semver()).matches()) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "invalid semver");
        }
        if (cmd.digest() == null || !DIGEST.matcher(cmd.digest()).matches()) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "invalid digest");
        }
        if (cmd.source() == null || !Pattern.compile("^[a-z][a-z0-9-]{0,31}$").matcher(cmd.source()).matches()) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "invalid source");
        }
        if (!safe(cmd.ownerId())) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "invalid owner");
        }
        boolean hasApp = cmd.applicationId() != null && !cmd.applicationId().isBlank();
        boolean hasEnv = cmd.environment() != null && !cmd.environment().isBlank();
        if (hasApp != hasEnv) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "application and environment must be provided together");
        }
        if (hasApp && (!safe(cmd.applicationId()) || !safe(cmd.environment()))) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "invalid application or environment");
        }
        if (cmd.role() == Role.ARTIFACT && (hasApp || hasEnv)) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "artifact registration cannot bind application");
        }
        if (cmd.role() != Role.ARTIFACT && !hasApp) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "baseline or capability requires application and environment");
        }
    }

    private static boolean safe(String value) {
        return value != null && TOKEN.matcher(value).matches();
    }

    static String sha256Hex(String text) {
        try {
            return java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    /** 来源追溯钩子：幂等重放时保留原始来源，同时记录本次来源供审计（不写入制品版本）。 */
    static final class RepositoryRecorder {
        private static final List<String> TRACE = new ArrayList<>();

        static void trace(String artifactId, String semver, String originalSource, String originalOwner,
                          String replaySource, String replayOwner) {
            synchronized (TRACE) {
                TRACE.add(artifactId + "|" + semver + "|" + originalSource + "|" + originalOwner + "|" + replaySource + "|" + replayOwner);
                if (TRACE.size() > 200) {
                    TRACE.remove(0);
                }
            }
        }

        static List<String> traces() {
            synchronized (TRACE) {
                return List.copyOf(TRACE);
            }
        }
    }

    /** 内存仓储实现：供本卡契约与纯规则验证使用，端口不变即可替换为 PostgreSQL 适配器。 */
    public static final class InMemoryRepository implements RegistryRepository {
        private final Map<String, ArtifactVersion> versions = new LinkedHashMap<>();
        private final Map<String, Integer> nextVersions = new TreeMap<>();
        private final Map<String, Boolean> bindings = new LinkedHashMap<>();
        private final Map<String, TargetBaseline> baselines = new LinkedHashMap<>();
        private final Map<String, Map<String, CapabilityView>> capabilities = new LinkedHashMap<>();

        @Override
        public Optional<ArtifactVersion> findVersion(String artifactId, String semver) {
            return Optional.ofNullable(versions.get(artifactId + "|" + semver));
        }

        @Override
        public int nextVersion(String artifactId) {
            int next = nextVersions.getOrDefault(artifactId, 0) + 1;
            nextVersions.put(artifactId, next);
            return next;
        }

        @Override
        public void saveVersion(ArtifactVersion version) {
            versions.put(version.artifactId() + "|" + version.semver(), version);
        }

        @Override
        public boolean bindingExists(String artifactId, String semver, Role role, String applicationId, String environment) {
            return bindings.containsKey(bindingKey(artifactId, semver, role, applicationId, environment));
        }

        @Override
        public void saveBinding(String artifactId, String semver, Role role, String applicationId, String environment,
                                String requestId, String source, String ownerId) {
            bindings.put(bindingKey(artifactId, semver, role, applicationId, environment), Boolean.TRUE);
        }

        @Override
        public void setTargetBaseline(String applicationId, String environment, TargetBaseline baseline) {
            baselines.put(applicationId + "|" + environment, baseline);
        }

        @Override
        public TargetBaseline targetBaseline(String applicationId, String environment) {
            return baselines.get(applicationId + "|" + environment);
        }

        @Override
        public void putCapability(String applicationId, String environment, CapabilityView capability) {
            capabilities.computeIfAbsent(applicationId + "|" + environment, key -> new LinkedHashMap<>())
                    .put(capability.artifactId(), capability);
        }

        @Override
        public List<CapabilityView> capabilities(String applicationId, String environment) {
            Map<String, CapabilityView> found = capabilities.get(applicationId + "|" + environment);
            return found == null ? List.of() : new ArrayList<>(found.values());
        }

        public int versionCount() {
            return versions.size();
        }

        public int bindingCount() {
            return bindings.size();
        }

        public int capabilityCount() {
            return capabilities.values().stream().mapToInt(Map::size).sum();
        }

        private static String bindingKey(String artifactId, String semver, Role role, String applicationId, String environment) {
            return artifactId + "|" + semver + "|" + role + "|" + applicationId + "|" + environment;
        }
    }
}
