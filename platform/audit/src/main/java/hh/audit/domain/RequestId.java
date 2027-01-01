package hh.audit.domain;

/** 请求号值对象：非空且限制长度，避免把未校验输入带入审计查询与展示。 */
public record RequestId(String value) {
    public RequestId {
        if (value == null || value.isBlank()) {
            throw new AuditDomainException("INVALID_REQUEST_ID");
        }
        value = value.trim();
        if (value.length() > 128) {
            throw new AuditDomainException("INVALID_REQUEST_ID");
        }
    }

    public static RequestId of(String value) {
        return new RequestId(value);
    }
}
