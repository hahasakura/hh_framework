package hh.database.boundary;

import com.tngtech.archunit.core.domain.JavaClass;
import com.tngtech.archunit.core.domain.JavaClasses;
import com.tngtech.archunit.core.domain.JavaMethod;
import com.tngtech.archunit.core.domain.JavaModifier;
import com.tngtech.archunit.core.importer.ClassFileImporter;
import com.tngtech.archunit.lang.ArchRule;
import com.tngtech.archunit.library.Architectures;
import org.junit.jupiter.api.Test;
import org.springframework.boot.autoconfigure.SpringBootApplication;

import javax.tools.DiagnosticCollector;
import javax.tools.JavaCompiler;
import javax.tools.JavaFileObject;
import javax.tools.StandardJavaFileManager;
import javax.tools.ToolProvider;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.function.Predicate;

import static com.tngtech.archunit.lang.syntax.ArchRuleDefinition.noClasses;
import static com.tngtech.archunit.library.dependencies.SlicesRuleDefinition.slices;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * F12 包边界规则（ArchUnit）：先真实编译 engineering/fixtures/boundaries 的夹具工作区，
 * 再按层/片/领域规则断言正例通过、反例被拦截。
 */
class PackageBoundaryRulesTest {

    /** 读取夹具根目录：优先系统属性 hh.root，其次环境变量 HH_F12_ROOT。 */
    private static Path fixtureRoot() {
        String root = System.getProperty("hh.root");
        if (root == null || root.isBlank()) {
            root = System.getenv("HH_F12_ROOT");
        }
        if (root == null || root.isBlank()) {
            root = Path.of("").toAbsolutePath().toString();
        }
        return Path.of(root).resolve("engineering/fixtures/boundaries/workspaces");
    }

    /** 用 JDK 编译器编译夹具工作区全部 Java 源文件，并返回 ArchUnit 导入的类。 */
    private static JavaClasses importFixture(String workspace) throws IOException {
        Path root = fixtureRoot().resolve(workspace);
        Path out = Files.createTempDirectory("f12-arch-" + workspace + "-");
        List<Path> sources = new ArrayList<>();
        try (var stream = Files.walk(root.resolve("modules"))) {
            stream.filter(p -> p.toString().endsWith(".java")).sorted().forEach(sources::add);
        }
        assertFalse(sources.isEmpty(), "夹具无源文件: " + workspace);
        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        assertNotNull(compiler, "需要 JDK 编译器");
        DiagnosticCollector<JavaFileObject> diagnostics = new DiagnosticCollector<>();
        try (StandardJavaFileManager files = compiler.getStandardFileManager(
                diagnostics, Locale.ROOT, StandardCharsets.UTF_8)) {
            var units = files.getJavaFileObjectsFromPaths(sources);
            List<String> options = List.of("-d", out.toString(), "-encoding", "UTF-8",
                    "-cp", System.getProperty("java.class.path"));
            Boolean ok = compiler.getTask(null, files, diagnostics, options, null, units).call();
            assertTrue(Boolean.TRUE.equals(ok),
                    "夹具编译失败: " + workspace + " " + diagnostics.getDiagnostics());
        }
        return new ClassFileImporter().importPath(out);
    }

    /** 正例校验：夹具中没有匹配类（如无领域层）时允许空规则通过。 */
    private static void checkPositive(ArchRule rule, JavaClasses classes) {
        rule.allowEmptyShould(true).check(classes);
    }

    /** 断言规则在夹具上产生违规（ArchUnit 违规抛出 AssertionError）。 */
    private static void assertViolation(ArchRule rule, JavaClasses classes, String fragment) {
        AssertionError error = assertThrows(AssertionError.class, () -> rule.check(classes));
        assertTrue(error.getMessage().contains(fragment),
                "违规信息应包含 " + fragment + "，实际: " + error.getMessage());
    }

    /** 收集公开方法签名中暴露 ..internal.. 类型的违规项。 */
    private static List<String> signatureLeaks(JavaClasses classes, Predicate<JavaClass> ownerFilter) {
        List<String> leaks = new ArrayList<>();
        for (JavaClass owner : classes) {
            if (!ownerFilter.test(owner)) {
                continue;
            }
            for (JavaMethod method : owner.getMethods()) {
                if (!method.getModifiers().contains(JavaModifier.PUBLIC)) {
                    continue;
                }
                List<JavaClass> types = new ArrayList<>();
                types.add(method.getRawReturnType());
                types.addAll(method.getRawParameterTypes());
                for (JavaClass type : types) {
                    if (type.getPackageName().contains(".internal")) {
                        leaks.add(owner.getName() + "#" + method.getName() + " -> " + type.getName());
                    }
                }
            }
        }
        return leaks;
    }

    @Test
    void ac01PublicPortLayeredArchitectureSatisfied() throws Exception {
        JavaClasses good = importFixture("good");
        Architectures.LayeredArchitecture layers = Architectures.layeredArchitecture()
                .consideringAllDependencies()
                .layer("api").definedBy("alpha.api..")
                .layer("alpha-internal").definedBy("alpha.internal..")
                .layer("beta").definedBy("beta..")
                .layer("boot").definedBy("boot..")
                .whereLayer("alpha-internal").mayOnlyBeAccessedByLayers("alpha-internal", "api")
                .whereLayer("beta").mayOnlyBeAccessedByLayers("beta", "boot")
                .whereLayer("boot").mayNotBeAccessedByAnyLayer();
        layers.check(good);
        slices().matching("(*)..").should().beFreeOfCycles().check(good);
    }

    @Test
    void ac01CyclicModuleDependencyDetected() throws Exception {
        JavaClasses bad = importFixture("bad-cycle");
        assertViolation(slices().matching("(*)..").should().beFreeOfCycles(), bad, "Cycle");
    }

    @Test
    void ac01SecondStartupEntryDetected() throws Exception {
        JavaClasses bad = importFixture("bad-second-entry");
        ArchRule singleEntry = noClasses().that().areAnnotatedWith(SpringBootApplication.class)
                .should().resideOutsideOfPackage("boot..");
        assertViolation(singleEntry, bad, "ExtraBoot");
        checkPositive(singleEntry, importFixture("good"));
    }

    @Test
    void ac03InternalPackageAccessDetected() throws Exception {
        ArchRule rule = noClasses().that().resideInAPackage("beta..")
                .should().accessClassesThat().resideInAPackage("alpha.internal..");
        assertViolation(rule, importFixture("bad-internal"), "AlphaEntity");
        checkPositive(rule, importFixture("good"));
    }

    @Test
    void ac03CrossModuleEntityImportDetected() throws Exception {
        ArchRule rule = noClasses().that().resideInAPackage("beta..")
                .should().dependOnClassesThat().haveSimpleNameEndingWith("Entity");
        assertViolation(rule, importFixture("bad-internal"), "AlphaEntity");
        checkPositive(rule, importFixture("good"));
    }

    @Test
    void ac03DomainSpringImportDetected() throws Exception {
        ArchRule rule = noClasses().that().resideInAPackage("..domain..")
                .should().dependOnClassesThat().resideInAnyPackage("org.springframework..");
        assertViolation(rule, importFixture("bad-domain"), "SpringDomain");
        checkPositive(rule, importFixture("good"));
    }

    @Test
    void ac03DomainJdbcImportDetected() throws Exception {
        ArchRule rule = noClasses().that().resideInAPackage("..domain..")
                .should().dependOnClassesThat().resideInAnyPackage("java.sql..", "javax.sql..", "jakarta.persistence..");
        assertViolation(rule, importFixture("bad-domain"), "JdbcDomain");
        checkPositive(rule, importFixture("good"));
    }

    @Test
    void ac03DomainHttpDtoImportDetected() throws Exception {
        ArchRule rule = noClasses().that().resideInAPackage("..domain..")
                .should().dependOnClassesThat().resideInAnyPackage("alpha.web.dto..");
        assertViolation(rule, importFixture("bad-domain"), "DtoDomain");
        checkPositive(rule, importFixture("good"));
    }

    @Test
    void ac03DomainCrossContextImportDetected() throws Exception {
        ArchRule rule = noClasses().that().resideInAPackage("..domain..")
                .should().dependOnClassesThat().resideInAPackage("beta..");
        assertViolation(rule, importFixture("bad-domain"), "CrossDomainDomain");
        checkPositive(rule, importFixture("good"));
    }

    @Test
    void ac03PortLeaksInternalTypeDetected() throws Exception {
        List<String> leaks = signatureLeaks(importFixture("bad-leak"),
                c -> c.getPackageName().startsWith("alpha.api"));
        assertFalse(leaks.isEmpty(), "公开端口签名泄露内部类型应被检出");
        assertTrue(leaks.stream().anyMatch(s -> s.contains("AlphaEntity")), leaks.toString());
        assertEquals(List.of(), signatureLeaks(importFixture("good"),
                c -> c.getPackageName().startsWith("alpha.api")));
    }

    @Test
    void ac03RemoteAdapterLeaksInternalTypeDetected() throws Exception {
        List<String> leaks = signatureLeaks(importFixture("bad-adapter"),
                c -> c.getRawInterfaces().stream().anyMatch(i -> i.getPackageName().endsWith(".api")));
        assertTrue(leaks.stream().anyMatch(s -> s.contains("rawEntity") && s.contains("AlphaEntity")), leaks.toString());
        assertEquals(List.of(), signatureLeaks(importFixture("good"),
                c -> c.getRawInterfaces().stream().anyMatch(i -> i.getPackageName().endsWith(".api"))));
    }
}
