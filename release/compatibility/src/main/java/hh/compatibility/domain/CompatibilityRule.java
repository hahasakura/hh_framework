package hh.compatibility.domain;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * V04 判定兼容组合与强制期限：同一 SDK 下按能力区分受影响候选包；强制期限后只拦截使用受影响能力的候选，
 * 合规候选保留灰度状态，修复包可正常发布；过期例外与未知组合不放行；规则不可用且无有效策略快照时暂停常规发布，
 * 但已有正常授权业务不依赖版本中心、不受影响。
 */
public final class CompatibilityRule {
    public enum Outcome { ALLOWED, REJECTED, PAUSED }

    public record Rule(String id, String capability, Instant deadline, boolean available) {
        public Rule {
            if (id == null || id.isBlank() || capability == null || capability.isBlank() || deadline == null) {
                throw new IllegalArgumentException("INVALID_RULE");
            }
        }
    }

    public record DeadlineException(String candidateId, Instant expiresAt, boolean approved) {
    }

    public record Candidate(String id, String sdkVersion, String capability, boolean usesAffectedCapability,
                            boolean fixedPackage, DeadlineException exception) {
    }

    public record PolicySnapshot(String snapshotId, Map<String, Rule> rules, Set<String> knownCombinations,
                                 Instant validUntil) {
    }

    public record Decision(String candidateId, Outcome outcome, String reason, boolean grayscale,
                           boolean regularReleasePaused, String ruleSource) {
        public boolean allowed() { return outcome == Outcome.ALLOWED; }
    }

    public record BatchDecision(String status, List<Decision> decisions, List<String> grayscaleKept,
                                List<String> blocked, List<String> fixedAllowed) {
    }

    private final Map<String, Rule> activeRules = new LinkedHashMap<>();
    private final Set<String> knownCombinations = new LinkedHashSet<>();
    private PolicySnapshot snapshot;

    public synchronized void registerRule(Rule rule) {
        activeRules.put(rule.id(), rule);
    }

    public synchronized void markRuleAvailable(String ruleId, boolean available) {
        Rule r = activeRules.get(ruleId);
        if (r == null) throw new IllegalArgumentException("RULE_NOT_FOUND");
        activeRules.put(ruleId, new Rule(r.id(), r.capability(), r.deadline(), available));
    }

    public synchronized void publishPolicySnapshot(PolicySnapshot s) {
        this.snapshot = s;
        if (s != null && s.knownCombinations() != null) knownCombinations.addAll(s.knownCombinations());
    }

    public synchronized void registerKnownCombination(String sdkVersion, String capability) {
        knownCombinations.add(comboKey(sdkVersion, capability));
    }

    /** 已有正常授权业务不依赖版本中心：规则不可用/暂停发布时该能力始终为 true。 */
    public boolean normalAuthorizationAvailable() {
        return true;
    }

    public synchronized Decision evaluate(Candidate candidate, Instant now) {
        if (candidate == null || candidate.id() == null || candidate.sdkVersion() == null || candidate.capability() == null || now == null) {
            throw new IllegalArgumentException("INVALID_INPUT");
        }
        Rule rule;
        String source;
        Set<String> combos;
        boolean usingSnapshot = false;
        Rule active = activeRules.values().stream().filter(r -> r.capability().equals(candidate.capability()) && r.available()).findFirst().orElseGet(() -> activeRules.values().stream().filter(Rule::available).findFirst().orElse(null));
        if (active != null) {
            rule = active;
            source = "RULE_CENTER";
            combos = knownCombinations;
        } else if (snapshotValid(now)) {
            rule = snapshot.rules().values().stream().filter(r -> r.capability().equals(candidate.capability())).findFirst().orElseGet(() -> snapshot.rules().values().stream().findFirst().orElse(null));
            source = "POLICY_SNAPSHOT";
            combinedCombos(candidate);
            combos = combinedCombos(candidate);
            usingSnapshot = true;
        } else {
            // 规则不可用且无有效策略快照：暂停常规发布
            return new Decision(candidate.id(), Outcome.PAUSED, "PAUSED_NO_POLICY_SNAPSHOT", false, true, "NONE");
        }
        if (rule == null) {
            return new Decision(candidate.id(), Outcome.PAUSED, "PAUSED_NO_RULE", false, true, source);
        }
        if (!combos.contains(comboKey(candidate.sdkVersion(), candidate.capability()))) {
            // 未知兼容组合不得放行
            return new Decision(candidate.id(), Outcome.REJECTED, "UNKNOWN_COMBINATION", false, false, source);
        }
        // 例外处理：过期例外不得放行（仅影响该候选）
        if (candidate.exception() != null && candidate.exception().candidateId().equals(candidate.id())) {
            if (!now.isBefore(candidate.exception().expiresAt()) || !candidate.exception().approved()) {
                return new Decision(candidate.id(), Outcome.REJECTED, "EXPIRED_EXCEPTION", false, false, source);
            }
        }
        boolean afterDeadline = now.isAfter(rule.deadline());
        boolean affected = afterDeadline && candidate.usesAffectedCapability() && !candidate.fixedPackage();
        if (affected) {
            if (candidate.exception() != null && candidate.exception().candidateId().equals(candidate.id())
                    && candidate.exception().approved() && now.isBefore(candidate.exception().expiresAt())) {
                return new Decision(candidate.id(), Outcome.ALLOWED, "VALID_EXCEPTION", true, false, source);
            }
            return new Decision(candidate.id(), Outcome.REJECTED, "AFFECTED_CAPABILITY_REJECTED", false, false, source);
        }
        if (afterDeadline && candidate.fixedPackage()) {
            return new Decision(candidate.id(), Outcome.ALLOWED, "FIX_PACKAGE_ALLOWED", true, false, source);
        }
        if (afterDeadline && !candidate.usesAffectedCapability()) {
            return new Decision(candidate.id(), Outcome.ALLOWED, "UNAFFECTED_ALLOWED", true, false, source);
        }
        return new Decision(candidate.id(), Outcome.ALLOWED, "COMPLIANT_BEFORE_DEADLINE", true, false, source);
    }

    /**
     * 混合批次：同版本不同能力下一批候选部分升级，合规/修复包保留灰度状态，受影响候选被拦截；
     * 仍保留合规候选的灰度状态，不因个别拦截而回退全部合规包。
     */
    public synchronized BatchDecision evaluateBatch(List<Candidate> candidates, Instant now) {
        List<Decision> decisions = new ArrayList<>();
        List<String> grayscaleKept = new ArrayList<>();
        List<String> blocked = new ArrayList<>();
        List<String> fixed = new ArrayList<>();
        for (Candidate c : candidates) {
            Decision d = evaluate(c, now);
            decisions.add(d);
            if (d.allowed()) {
                grayscaleKept.add(c.id());
                if (c.fixedPackage()) fixed.add(c.id());
            } else if (d.outcome() == Outcome.REJECTED) {
                blocked.add(c.id());
            }
        }
        String status;
        if (blocked.isEmpty() && !grayscaleKept.isEmpty()) status = "ALL_ALLOWED";
        else if (!blocked.isEmpty() && !grayscaleKept.isEmpty()) status = "PARTIAL_UPGRADE_GRAYSCALE_KEPT";
        else if (!blocked.isEmpty()) status = "ALL_BLOCKED";
        else status = "PAUSED";
        return new BatchDecision(status, decisions, grayscaleKept, blocked, fixed);
    }

    private boolean snapshotValid(Instant now) {
        return snapshot != null && (snapshot.validUntil() == null || now.isBefore(snapshot.validUntil()));
    }

    private Set<String> combinedCombos(Candidate c) {
        Set<String> all = new LinkedHashSet<>(knownCombinations);
        if (snapshot != null && snapshot.knownCombinations() != null) all.addAll(snapshot.knownCombinations());
        return all;
    }

    private static String comboKey(String sdkVersion, String capability) {
        return sdkVersion + "|" + capability;
    }
}
