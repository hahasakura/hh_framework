package hh.audit.domain;

/** 冻结读取端口：只读判断某条审计事实是否被冻结，冻结记录不纳入可清数量。 */
@FunctionalInterface
public interface FreezeReader {
    boolean isFrozen(AuditFact fact);
}
