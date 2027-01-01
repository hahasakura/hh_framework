package hh.audit.domain;

/** 审计领域统一异常：携带稳定错误码，供应用层映射拒绝原因。 */
public class AuditDomainException extends RuntimeException {
    private final String reason;

    public AuditDomainException(String reason) {
        super(reason);
        this.reason = reason;
    }

    public String reason() {
        return reason;
    }
}
