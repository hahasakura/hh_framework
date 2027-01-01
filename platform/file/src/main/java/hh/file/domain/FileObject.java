package hh.file.domain;

import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * P11 受限文件服务（V3-B06 / V3-A11）：真实字节上传计算 SHA-256 摘要，确认后允许授权下载且摘要一致；
 * 重复确认不增加关联，清理仅命中过期未绑定对象且与确认竞争不误删；错误租户、未确认对象、超限文件、
 * 权限撤销后的直链均不可访问；同一对象可绑定不同授权范围的多个引用，撤掉一个引用权限其旧地址立即失效、
 * 另一合法引用仍可下载；跨副本撤权提交立即拒绝旧链接，权威状态不可用时失败关闭。
 */
public final class FileObject {
    public static final class FileException extends RuntimeException {
        private final String reason;
        public FileException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Download(byte[] content, String sha256) {
    }

    /** 清理候选摘要：仅用于预览，不携带文件字节；activeReferences 为当前仍有效的引用数。 */
    public record CleanupCandidate(String objectId, long bytes, String sha256, Instant expiresAt, int activeReferences) {
    }

    private static final class Obj {
        String id;
        String tenantId;
        byte[] content;
        String sha256;
        String status = "STAGING";
        Instant expiresAt;
        long epoch;
        String creator;
        final Map<String, Reference> refs = new LinkedHashMap<>();
    }

    private static final class Reference {
        String refId;
        String token;
        String scope;
        boolean active = true;
        long epoch;
    }

    /** 跨副本共享权威存储：对象、引用、租户撤权纪元与权威可用开关。 */
    public static final class Store {
        final Map<String, Obj> objects = new LinkedHashMap<>();
        final Map<String, String> tokenIndex = new LinkedHashMap<>();
        final Map<String, Long> epochs = new LinkedHashMap<>();
        final Map<String, Boolean> authoritative = new LinkedHashMap<>();
        long seq = 0;

        public synchronized long epoch(String tenantId) {
            return epochs.getOrDefault(tenantId, 1L);
        }

        public synchronized void setAuthoritative(String tenantId, boolean available) {
            authoritative.put(tenantId, available);
        }

        public synchronized long revokeCommit(String tenantId) {
            long next = epoch(tenantId) + 1;
            epochs.put(tenantId, next);
            return next;
        }
    }

    private final Store store;

    public FileObject(Store store) {
        if (store == null) throw new FileException("INVALID_INPUT");
        this.store = store;
    }

    /** 上传真实字节：超过上限拒绝；未确认前不可下载；到期未确认对象可被清理。 */
    public synchronized String upload(String tenantId, String filename, byte[] bytes, int maxBytes, Duration stagingTtl, Instant now) {
        if (tenantId == null || tenantId.isBlank() || filename == null || filename.isBlank() || bytes == null || now == null
                || stagingTtl == null || stagingTtl.isNegative() || maxBytes <= 0) {
            throw new FileException("INVALID_INPUT");
        }
        if (bytes.length > maxBytes) throw new FileException("FILE_TOO_LARGE");
        Obj o = new Obj();
        o.id = "file-" + (++store.seq);
        o.tenantId = tenantId;
        o.content = bytes.clone();
        o.sha256 = sha256(bytes);
        o.status = "STAGING";
        o.expiresAt = now.plus(stagingTtl);
        o.epoch = store.epoch(tenantId);
        store.objects.put(o.id, o);
        return o.id;
    }

    /** 确认对象：重复确认不增加关联；已过期被清理的对象不可确认。 */
    public synchronized String confirm(String tenantId, String objectId, String actor, Instant now) {
        Obj o = object(tenantId, objectId);
        if (o == null) throw new FileException("OBJECT_EXPIRED");
        if (!o.tenantId.equals(tenantId)) throw new FileException("WRONG_TENANT");
        if ("CONFIRMED".equals(o.status)) return o.sha256;
        if (!now.isBefore(o.expiresAt)) throw new FileException("OBJECT_EXPIRED");
        o.status = "CONFIRMED";
        o.creator = actor;
        return o.sha256;
    }

    /** 绑定引用：同一对象可绑定不同授权范围的多个引用；旧地址立即受各自引用状态与租户纪元约束。 */
    public synchronized String bind(String tenantId, String objectId, String refId, String scope) {
        Obj o = object(tenantId, objectId);
        if (o == null) throw new FileException("OBJECT_EXPIRED");
        if (!"CONFIRMED".equals(o.status)) throw new FileException("NOT_CONFIRMED");
        Reference r = new Reference();
        r.refId = refId;
        r.token = "ref-" + refId + "-" + (++store.seq);
        r.scope = scope;
        r.epoch = store.epoch(tenantId);
        o.refs.put(refId, r);
        store.tokenIndex.put(r.token, o.id + "|" + refId);
        return r.token;
    }

    /** 撤销单个引用权限：该引用旧地址立即失效，不影响同一对象的其他合法引用。 */
    public synchronized void revokeReference(String tenantId, String objectId, String refId) {
        Obj o = object(tenantId, objectId);
        if (o == null) throw new FileException("OBJECT_EXPIRED");
        Reference r = o.refs.get(refId);
        if (r != null) r.active = false;
    }

    /** 实际下载接口：校验权威可用、租户、确认状态、引用有效与撤权纪元；返回字节与摘要与上传一致。 */
    public synchronized Download download(String tenantId, String objectId, String refId, String token, Instant now) {
        Boolean avail = store.authoritative.get(tenantId);
        if (Boolean.FALSE.equals(avail)) {
            // 权威状态不可用：失败关闭，不认可旧链接
            throw new FileException("AUTHORITATIVE_UNAVAILABLE");
        }
        Obj o = store.objects.get(objectId);
        if (o == null) throw new FileException("NOT_FOUND");
        if (!o.tenantId.equals(tenantId)) throw new FileException("WRONG_TENANT");
        if (!"CONFIRMED".equals(o.status)) throw new FileException("NOT_CONFIRMED");
        if (!Objects.equals(o.epoch, store.epoch(tenantId))) throw new FileException("REVOKED");
        Reference r = o.refs.get(refId);
        if (r == null || !r.active) throw new FileException("REFERENCE_REVOKED");
        if (!r.token.equals(token)) throw new FileException("TOKEN_MISMATCH");
        if (!Objects.equals(r.epoch, store.epoch(tenantId))) throw new FileException("REVOKED");
        return new Download(o.content.clone(), sha256(o.content));
    }

    /** 清理仅命中过期未绑定对象；已确认或存在引用的对象不删除；与确认竞争不误删。 */
    public synchronized int cleanupExpired(Instant now) {
        if (now == null) throw new FileException("INVALID_INPUT");
        List<String> remove = new ArrayList<>();
        for (Obj o : store.objects.values()) {
            if (!"CONFIRMED".equals(o.status) && o.refs.isEmpty()
                    && (o.expiresAt == null || !now.isBefore(o.expiresAt))) {
                remove.add(o.id);
            }
        }
        for (String id : remove) store.objects.remove(id);
        return remove.size();
    }

    /** 解除引用：与撤销同义，供文件管理页释放引用计数；不影响其他仍有效的引用。 */
    public synchronized void unbind(String tenantId, String objectId, String refId) {
        revokeReference(tenantId, objectId, refId);
    }

    /** 统计仅仍有效的引用，失效引用不阻止对象到期清理。 */
    public synchronized int activeReferenceCount(String objectId) {
        Obj o = store.objects.get(objectId);
        if (o == null) throw new FileException("NOT_FOUND");
        int active = 0;
        for (Reference r : o.refs.values()) if (r.active) active++;
        return active;
    }

    /** 清理预览：列出到期且无有效引用的对象，只读不删除；最后引用解除且过期后才进入候选。 */
    public synchronized List<CleanupCandidate> previewCleanup(String tenantId, Instant now) {
        if (tenantId == null || tenantId.isBlank() || now == null) throw new FileException("INVALID_INPUT");
        List<CleanupCandidate> result = new ArrayList<>();
        for (Obj o : store.objects.values()) {
            if (!o.tenantId.equals(tenantId)) continue;
            if (o.expiresAt == null || now.isBefore(o.expiresAt)) continue;
            int active = 0;
            for (Reference r : o.refs.values()) if (r.active) active++;
            if (active == 0) {
                result.add(new CleanupCandidate(o.id, o.content.length, o.sha256, o.expiresAt, 0));
            }
        }
        return result;
    }

    /** 执行本租户到期且无有效引用的清理；预览不会调用本方法，调用后返回实际删除数量。 */
    public synchronized int executeCleanup(String tenantId, Instant now) {
        if (tenantId == null || tenantId.isBlank() || now == null) throw new FileException("INVALID_INPUT");
        List<String> remove = new ArrayList<>();
        for (Obj o : store.objects.values()) {
            if (!o.tenantId.equals(tenantId) || o.expiresAt == null || now.isBefore(o.expiresAt)) continue;
            int active = 0;
            for (Reference r : o.refs.values()) if (r.active) active++;
            if (active == 0) remove.add(o.id);
        }
        for (String id : remove) {
            Obj o = store.objects.remove(id);
            if (o != null) o.refs.values().forEach(r -> store.tokenIndex.remove(r.token));
        }
        return remove.size();
    }

    /** 跨副本撤权提交：推进租户纪元，旧链接在该租户的所有副本立即拒绝。 */
    public synchronized long revokeCommit(String tenantId) {
        return store.revokeCommit(tenantId);
    }

    public synchronized void setAuthoritative(String tenantId, boolean available) {
        store.setAuthoritative(tenantId, available);
    }

    public synchronized String status(String objectId) {
        Obj o = store.objects.get(objectId);
        if (o == null) throw new FileException("NOT_FOUND");
        return o.status;
    }

    public synchronized int referenceCount(String objectId) {
        Obj o = store.objects.get(objectId);
        if (o == null) throw new FileException("NOT_FOUND");
        return o.refs.size();
    }

    private Obj object(String tenantId, String objectId) {
        Obj o = store.objects.get(objectId);
        if (o == null) return null;
        if (!o.tenantId.equals(tenantId)) throw new FileException("WRONG_TENANT");
        return o;
    }

    private static String sha256(byte[] bytes) {
        try {
            return Base64.getUrlEncoder().withoutPadding().encodeToString(
                    MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }
}
