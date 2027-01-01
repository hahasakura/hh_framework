package hh.runtime.domain;

/**
 * M05 值对象：审批对象的调用方引用。只存非敏感引用，实例不持有申请对象本身，不修改申请对象。
 */
public record ObjectRef(String value) {
    public ObjectRef {
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException("INVALID_OBJECT_REF");
        }
    }
}
