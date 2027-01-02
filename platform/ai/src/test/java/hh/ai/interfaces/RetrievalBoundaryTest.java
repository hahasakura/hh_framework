package hh.ai.interfaces;

import static org.junit.jupiter.api.Assertions.*;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

class RetrievalBoundaryTest {
    private static final String T1_SECRET = "T1-机密-合同金额-9981";
    private static final String T2_SECRET = "T2-机密-客户名单-7723";
    private static final String SHARED_QUERY = "机密";

    private RetrievalTest.RetrievalService fixture() {
        var service = new RetrievalTest.RetrievalService();
        service.addDocument(new RetrievalTest.Document("doc-t1", "T1", "chunk-t1",
                Set.of("reader-t1"), Set.of(), T1_SECRET));
        service.addDocument(new RetrievalTest.Document("doc-t2", "T2", "chunk-t2",
                Set.of("reader-t2"), Set.of(), T2_SECRET));
        return service;
    }

    private RetrievalTest.Principal userT1() {
        return new RetrievalTest.Principal("u-t1", Set.of("T1"), Set.of("reader-t1"));
    }

    private RetrievalTest.Principal userT2() {
        return new RetrievalTest.Principal("u-t2", Set.of("T2"), Set.of("reader-t2"));
    }

    private RetrievalTest.ModelGateway localGateway(List<String> prompts) {
        return new RetrievalTest.ModelGateway() {
            @Override public boolean external() { return false; }
            @Override public String complete(String prompt) { prompts.add(prompt); return "本地摘要"; }
        };
    }

    @Test
    void ac01AuthorizedUserLocatesSourceAndCitations() {
        var service = fixture();
        var answer = service.recall(userT1(), SHARED_QUERY);
        assertEquals(1, answer.candidates().size());
        assertEquals("doc-t1", answer.candidates().get(0).docId());
        assertEquals("chunk-t1", answer.citations().get(0).chunkId());
        assertTrue(answer.context().contains(T1_SECRET));
        assertFalse(answer.context().contains(T2_SECRET));
        assertEquals(T1_SECRET, service.download(userT1(), "doc-t1"));
        assertEquals("doc-t1", service.cite(userT1(), "doc-t1").docId());
    }

    @Test
    void ac01RevocationBlocksRecallIncludingCacheHit() {
        var service = fixture();
        assertEquals(1, service.recall(userT1(), SHARED_QUERY).candidates().size());
        assertEquals(1, service.cachedRecall(userT1(), SHARED_QUERY).size());
        service.revoke("T1", "u-t1");
        assertTrue(service.recall(userT1(), SHARED_QUERY).candidates().isEmpty());
        assertTrue(service.cachedRecall(userT1(), SHARED_QUERY).isEmpty());
    }

    @Test
    void ac01RevocationBlocksOldCitationAndDownload() {
        var service = fixture();
        var citation = service.cite(userT1(), "doc-t1");
        assertEquals("chunk-t1", citation.chunkId());
        service.revoke("T1", "u-t1");
        var citeError = assertThrows(RetrievalTest.RetrievalDenied.class, () -> service.cite(userT1(), "doc-t1"));
        assertEquals("DOCUMENT_FORBIDDEN", citeError.code);
        var downloadError = assertThrows(RetrievalTest.RetrievalDenied.class, () -> service.download(userT1(), "doc-t1"));
        assertEquals("DOCUMENT_FORBIDDEN", downloadError.code);
    }

    @Test
    void ac02UnauthorizedDocumentsExcludedFromCandidatesContextCitationsAndLogs() {
        var service = fixture();
        var prompts = new ArrayList<String>();
        var answer = service.ask(userT1(), SHARED_QUERY, localGateway(prompts));
        assertTrue(answer.candidates().stream().noneMatch(c -> c.docId().equals("doc-t2")));
        assertTrue(answer.citations().stream().noneMatch(c -> c.docId().equals("doc-t2")));
        assertFalse(answer.context().contains(T2_SECRET));
        assertFalse(answer.answer().contains(T2_SECRET));
        assertTrue(answer.logs().stream().noneMatch(l -> l.contains(T2_SECRET) || l.contains("doc-t2")));
        assertTrue(service.auditLogs().stream().noneMatch(l -> l.contains(T2_SECRET) || l.contains("doc-t2")));
        // 未授权文档 ID 与内容也不能进入上下文、引用或模型提示
        var t2 = service.recall(userT2(), SHARED_QUERY);
        assertTrue(t2.candidates().stream().noneMatch(c -> c.docId().equals("doc-t1")));
        assertFalse(t2.context().contains(T1_SECRET));
        assertTrue(prompts.stream().noneMatch(p -> p.contains(T2_SECRET)));
    }

    @Test
    void ac02ExternalModelNeverReceivesCustomerData() {
        var service = fixture();
        var sent = new ArrayList<String>();
        RetrievalTest.ModelGateway external = new RetrievalTest.ModelGateway() {
            @Override public boolean external() { return true; }
            @Override public String complete(String prompt) { sent.add(prompt); return "不应调用"; }
        };
        var error = assertThrows(RetrievalTest.RetrievalDenied.class,
                () -> service.ask(userT1(), SHARED_QUERY, external));
        assertEquals("EXTERNAL_MODEL_FORBIDDEN", error.code);
        assertTrue(sent.isEmpty(), "外部模型不得收到客户数据");
        assertTrue(service.auditLogs().stream().noneMatch(l -> l.contains(T1_SECRET) || l.contains(T2_SECRET)));
    }

    @Test
    void ac02VisibilityMatrixAcrossTenantsRolesAndRevokedUsers() {
        var service = fixture();
        // 跨租户不可见
        assertTrue(service.recall(userT1(), "").candidates().stream().noneMatch(c -> c.docId().equals("doc-t2")));
        assertTrue(service.recall(userT2(), "").candidates().stream().noneMatch(c -> c.docId().equals("doc-t1")));
        // 同租户但无角色不可见
        var noRole = new RetrievalTest.Principal("u-norole", Set.of("T1"), Set.of("viewer"));
        assertTrue(service.recall(noRole, SHARED_QUERY).candidates().isEmpty());
        assertThrows(RetrievalTest.RetrievalDenied.class, () -> service.download(noRole, "doc-t1"));
        // 显式用户授权可见
        service.addDocument(new RetrievalTest.Document("doc-t1-user", "T1", "chunk-t1-user",
                Set.of(), Set.of("u-direct"), "定向授权内容"));
        var direct = new RetrievalTest.Principal("u-direct", Set.of("T1"), Set.of());
        assertEquals(1, service.recall(direct, "定向授权").candidates().size());
        // 撤权后不可见且引用/下载被拒绝
        service.revoke("T1", "u-direct");
        assertTrue(service.recall(direct, "定向授权").candidates().isEmpty());
        assertThrows(RetrievalTest.RetrievalDenied.class, () -> service.download(direct, "doc-t1-user"));
    }
}
