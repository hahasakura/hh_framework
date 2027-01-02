package hh.ai.interfaces;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * X06 授权检索边界入口：T1/T2 合成文档只读问答。
 * 召回、引用、下载三次核权；撤权后旧会话与缓存命中同样重新核权；
 * 未授权文档不进入候选、上下文、引用或日志；客户数据不发送给外部模型。
 */
public final class RetrievalTest {
    private RetrievalTest() {}

    public record Principal(String userId, Set<String> tenants, Set<String> roles) {
        public Principal {
            tenants = Set.copyOf(tenants);
            roles = Set.copyOf(roles);
        }
    }

    public record Document(String docId, String tenantId, String chunkId, Set<String> allowedRoles,
                           Set<String> allowedUsers, String content) {
        public Document {
            allowedRoles = Set.copyOf(allowedRoles);
            allowedUsers = Set.copyOf(allowedUsers);
        }
    }

    public record Chunk(String docId, String chunkId, String text) {}

    public record Citation(String docId, String chunkId, String text) {}

    public record Answer(String answer, List<Chunk> candidates, String context,
                         List<Citation> citations, List<String> logs) {}

    public static final class RetrievalDenied extends RuntimeException {
        public final String code;
        public RetrievalDenied(String code) { super(code); this.code = code; }
    }

    public interface ModelGateway {
        boolean external();
        String complete(String prompt);
    }

    /** 合成本地测试检索器：所有数据均在内存中，不联网。 */
    public static final class RetrievalService {
        private final Map<String, Document> documents = new LinkedHashMap<>();
        private final Map<String, Set<String>> revokedUsers = new LinkedHashMap<>();
        private final Map<String, List<Chunk>> cache = new LinkedHashMap<>();
        private final List<String> auditLogs = new ArrayList<>();

        public void addDocument(Document document) {
            documents.put(document.docId(), document);
        }

        /** 模拟撤权：后续召回、引用与下载均重新核权，不信任旧缓存。 */
        public void revoke(String tenantId, String userId) {
            revokedUsers.computeIfAbsent(tenantId, k -> new LinkedHashSet<>()).add(userId);
            cache.remove(userId + "|*");
        }

        public boolean canRead(Principal principal, Document document) {
            if (principal == null || document == null) return false;
            if (!principal.tenants().contains(document.tenantId())) return false;
            if (revokedUsers.getOrDefault(document.tenantId(), Set.of()).contains(principal.userId())) return false;
            boolean userAllowed = document.allowedUsers().contains(principal.userId());
            boolean roleAllowed = document.allowedRoles().stream().anyMatch(principal.roles()::contains);
            return userAllowed || roleAllowed;
        }

        private List<Document> authorizedMatches(Principal principal, String query) {
            List<Document> matched = new ArrayList<>();
            for (Document doc : documents.values()) {
                if (canRead(principal, doc) && (query == null || query.isBlank()
                        || doc.content().contains(query) || doc.docId().contains(query))) {
                    matched.add(doc);
                }
            }
            return matched;
        }

        /** 召回阶段：逐文档核权，仅授权文档进入候选、上下文与日志。 */
        public Answer recall(Principal principal, String query) {
            List<Document> matched = authorizedMatches(principal, query);
            List<Chunk> candidates = new ArrayList<>();
            List<Citation> citations = new ArrayList<>();
            StringBuilder context = new StringBuilder();
            for (Document doc : matched) {
                Chunk chunk = new Chunk(doc.docId(), doc.chunkId(), doc.content());
                candidates.add(chunk);
                citations.add(new Citation(doc.docId(), doc.chunkId(), doc.content()));
                context.append(doc.content()).append('\n');
            }
            cache.put(principal.userId() + "|" + (query == null ? "" : query), List.copyOf(candidates));
            String log = "RECALL user=" + (principal == null ? "anonymous" : principal.userId())
                    + " results=" + matched.size();
            auditLogs.add(log);
            List<String> visibleLogs = new ArrayList<>();
            visibleLogs.add(log);
            return new Answer("", List.copyOf(candidates), context.toString(), List.copyOf(citations), visibleLogs);
        }

        /** 缓存命中同样重新核权，撤权后不再返回原资料。 */
        public List<Chunk> cachedRecall(Principal principal, String query) {
            String key = principal.userId() + "|" + (query == null ? "" : query);
            List<Chunk> cached = cache.getOrDefault(key, List.of());
            List<Chunk> visible = new ArrayList<>();
            for (Chunk chunk : cached) {
                Document doc = documents.get(chunk.docId());
                if (doc != null && canRead(principal, doc)) visible.add(chunk);
            }
            return List.copyOf(visible);
        }

        /** 引用阶段再次核权：旧引用在撤权后不可读。 */
        public Citation cite(Principal principal, String docId) {
            Document doc = documents.get(docId);
            if (doc == null || !canRead(principal, doc)) {
                auditLogs.add("CITE_DENIED");
                throw new RetrievalDenied("DOCUMENT_FORBIDDEN");
            }
            return new Citation(doc.docId(), doc.chunkId(), doc.content());
        }

        /** 下载阶段第三次核权：撤权后旧会话不可再取回原文。 */
        public String download(Principal principal, String docId) {
            Document doc = documents.get(docId);
            if (doc == null || !canRead(principal, doc)) {
                auditLogs.add("DOWNLOAD_DENIED");
                throw new RetrievalDenied("DOCUMENT_FORBIDDEN");
            }
            return doc.content();
        }

        /** 只读问答：仅将已授权上下文交给本地模型；外部模型一律拒绝接收客户数据。 */
        public Answer ask(Principal principal, String query, ModelGateway gateway) {
            if (gateway == null || gateway.external()) {
                auditLogs.add("EXTERNAL_MODEL_FORBIDDEN");
                throw new RetrievalDenied("EXTERNAL_MODEL_FORBIDDEN");
            }
            Answer recalled = recall(principal, query);
            String prompt = recalled.context();
            String answer = gateway.complete(prompt);
            return new Answer(answer, recalled.candidates(), prompt, recalled.citations(), recalled.logs());
        }

        public List<String> auditLogs() { return List.copyOf(auditLogs); }
    }
}
