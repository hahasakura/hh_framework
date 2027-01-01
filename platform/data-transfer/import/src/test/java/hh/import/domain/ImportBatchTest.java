package hh.imports.domain;

import static org.junit.jupiter.api.Assertions.*;

import hh.imports.domain.ImportBatch.BatchReceipt;
import hh.imports.domain.ImportBatch.ImportException;
import hh.imports.domain.ImportBatch.RowError;
import hh.imports.domain.ImportBatch.TemplateView;
import hh.imports.domain.ImportBatch.ValidationResult;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class ImportBatchTest {
    private static final String T = "T1";
    private static final String M = "m1";
    private static final String GOOD_CSV = "id,name,email\n1,张三,zhang@example.com\n2,李四,li@example.com\n";
    private static final String BAD_CSV = "id,name,email\n1,张三,zhang@example.com\n2,,bad-email\n1,王五,wang@example.com\n";
    private ImportBatch imports;

    @BeforeEach
    void setUp() {
        imports = new ImportBatch();
        imports.registerTemplate(T, "members", 1, List.of("id", "name", "email"), Set.of());
        imports.putFile(T, "file-good", GOOD_CSV);
        imports.setPermissions(T, M, Set.of(
                "import.validate", "import.confirm", "import.receipt.read", "import.sensitive"));
    }

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (ImportException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01ValidBatchCommitsOnceReplayIdempotentAndInvalidReceiptHasRowColumnCode() {
        TemplateView template = imports.template(T, "members");
        assertEquals(1, template.version());
        assertEquals(List.of("id", "name", "email"), template.columns());

        ValidationResult valid = imports.validate(T, M, "file-good", 1, "members");
        assertEquals("VALIDATED", valid.status());
        assertEquals(0, valid.errorsCount());
        assertNull(valid.errorRef());
        assertEquals(1, valid.version());
        // 试校验不写业务数据
        assertTrue(imports.committedRecords(T).isEmpty());
        BatchReceipt first = imports.confirm(T, M, valid.batchId(), valid.digest(), valid.version());
        assertEquals("COMMITTED", first.status());
        assertEquals(2, first.recordCount());
        assertEquals(2, imports.committedRecords(T).size());
        BatchReceipt replay = imports.confirm(T, M, valid.batchId(), valid.digest(), valid.version());
        assertEquals(first.jobId(), replay.jobId());
        assertEquals(first.recordCount(), replay.recordCount());
        assertEquals(2, imports.committedRecords(T).size());

        imports.putFile(T, "file-bad", BAD_CSV);
        ValidationResult invalid = imports.validate(T, M, "file-bad", 1, "members");
        assertEquals("INVALID", invalid.status());
        assertTrue(invalid.errorsCount() >= 2);
        assertNotNull(invalid.errorRef());
        List<RowError> errors = imports.readReceipt(T, M, invalid.errorRef());
        assertTrue(errors.stream().anyMatch(e -> e.row() == 3 && e.column() == 2 && e.code().equals("REQUIRED_MISSING")));
        assertTrue(errors.stream().anyMatch(e -> e.row() == 3 && e.column() == 3 && e.code().equals("INVALID_EMAIL")));
        assertTrue(errors.stream().anyMatch(e -> e.row() == 4 && e.column() == 1 && e.code().equals("DUPLICATE_KEY")));
        assertReason("BATCH_INVALID",
                () -> imports.confirm(T, M, invalid.batchId(), invalid.digest(), invalid.version()));
        assertEquals(2, imports.committedRecords(T).size());
        assertTrue(imports.auditEvents(T).stream().anyMatch(e -> e.action().equals("import.confirm.success")));
    }

    @Test
    void ac02CrossTenantSensitiveColumnAndExpiredTemplateRejectedWithoutPartialRecords() {
        imports.putFile("T2", "file-t2", GOOD_CSV);
        assertReason("CROSS_TENANT", () -> imports.validate(T, M, "file-t2", 1, "members"));

        imports.registerTemplate(T, "payroll", 1, List.of("id", "salary"), Set.of("salary"));
        imports.putFile(T, "file-pay", "id,salary\n1,9000\n");
        imports.setPermissions(T, M, Set.of("import.validate", "import.confirm", "import.receipt.read"));
        assertReason("SENSITIVE_COLUMN_FORBIDDEN", () -> imports.validate(T, M, "file-pay", 1, "payroll"));

        imports.setPermissions(T, M, Set.of(
                "import.validate", "import.confirm", "import.receipt.read", "import.sensitive"));
        imports.registerTemplate(T, "members", 2, List.of("id", "name", "email"), Set.of());
        imports.expireTemplate(T, "members", 2);
        assertReason("TEMPLATE_EXPIRED", () -> imports.validate(T, M, "file-good", 2, "members"));
        assertTrue(imports.committedRecords(T).isEmpty());

        imports.setPermissions(T, M, Set.of("import.validate", "import.confirm"));
        assertReason("UNAUTHORIZED_RECEIPT", () -> imports.readReceipt(T, M, "error-missing"));
        assertTrue(imports.committedRecords(T).isEmpty());
    }

    @Test
    void ac02RoleTenantTemplateFileChangesAfterValidateDeniedAndZeroWrite() {
        ValidationResult batch = imports.validate(T, M, "file-good", 1, "members");
        imports.setPermissions(T, M, Set.of("import.validate", "import.confirm"));
        assertReason("PERMISSION_CHANGED",
                () -> imports.confirm(T, M, batch.batchId(), batch.digest(), batch.version()));
        assertTrue(imports.committedRecords(T).isEmpty());

        imports.setPermissions(T, M, Set.of("import.validate", "import.confirm", "import.receipt.read"));
        ValidationResult batch2 = imports.validate(T, M, "file-good", 1, "members");
        imports.setTenantSuspended(T, true);
        assertReason("TENANT_SUSPENDED",
                () -> imports.confirm(T, M, batch2.batchId(), batch2.digest(), batch2.version()));
        imports.setTenantSuspended(T, false);
        assertReason("DIGEST_MISMATCH",
                () -> imports.confirm(T, M, batch2.batchId(), "wrong-digest", batch2.version()));
        assertReason("VERSION_CONFLICT",
                () -> imports.confirm(T, M, batch2.batchId(), batch2.digest(), 99));

        imports.putFile(T, "file-good", "id,name,email\n3,王五,wang@example.com\n");
        assertReason("DATA_CHANGED",
                () -> imports.confirm(T, M, batch2.batchId(), batch2.digest(), batch2.version()));
        assertTrue(imports.committedRecords(T).isEmpty());
    }

    @Test
    void ac02WriterFailureInMiddleOfBatchRollsBackWholeBatchZeroPartialRecords() {
        ValidationResult batch = imports.validate(T, M, "file-good", 1, "members");
        assertReason("COMMIT_FAILED", () -> imports.confirmWithWriter(
                T, M, batch.batchId(), batch.digest(), batch.version(), rows -> {
                    assertTrue(rows.size() == 2);
                    throw new IllegalStateException("row 2 failed");
                }));
        assertTrue(imports.committedRecords(T).isEmpty());
        assertTrue(imports.auditEvents(T).stream().anyMatch(e -> e.detail().equals("COMMIT_FAILED")));
        // 失败后仍为 VALIDATED，可在条件恢复后整批重试
        BatchReceipt receipt = imports.confirm(T, M, batch.batchId(), batch.digest(), batch.version());
        assertEquals(2, receipt.recordCount());
        assertEquals(2, imports.committedRecords(T).size());
    }
}
