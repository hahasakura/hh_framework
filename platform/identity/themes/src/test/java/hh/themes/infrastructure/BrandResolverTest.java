package hh.themes.infrastructure;

import static org.junit.jupiter.api.Assertions.*;
import hh.themes.infrastructure.BrandResolver.Entry;
import hh.themes.infrastructure.BrandResolver.EntryMode;
import hh.themes.infrastructure.BrandResolver.Resolution;
import hh.themes.infrastructure.BrandResolver.ThemeException;
import hh.themes.infrastructure.BrandResolver.ThemeResource;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class BrandResolverTest {
    private static final Instant NOW=Instant.parse("2027-01-01T00:00:00Z");
    private BrandResolver resolver;
    private Map<String,String> assets;
    private Map<String,String> rules;
    @BeforeEach void setUp(){
        resolver=new BrandResolver("MFA");
        resolver.registerEntry("default.hh.test",new Entry(EntryMode.DEFAULT,null,"default",null,0,0,"PASSWORD","default"));
        resolver.registerEntry("theme.hh.test",new Entry(EntryMode.THEME,"tenant-a","tenant-a","t1",2,1,"MFA","default"));
        resolver.registerEntry("custom.hh.test",new Entry(EntryMode.CUSTOM,"tenant-b","tenant-b","t2",1,1,"SSO_MFA","default"));
        resolver.trustTenant("tenant-a"); resolver.trustTenant("tenant-b"); resolver.approveTemplate("tpl-approved");
        assets=Map.of("css","body{color:#1f2329}","logo","logo.svg","primaryColor","#00aa88");
        rules=Map.of("identifier","required","credential","required");
    }
    private static void assertReason(String expected, Runnable call){ try{ call.run(); }catch(ThemeException e){ assertEquals(expected,e.reason()); return; } throw new AssertionError("expected "+expected); }
    private ThemeResource res(String themeId,int version,boolean approved,String tpl,Map<String,String> a,boolean form,Map<String,String> r,String auth,Instant expires){
        return new ThemeResource(themeId,version,approved,tpl,a,form,r,auth,expires);
    }
    @Test void ac01ThreeEntriesBrowserIsolationNoCredentialsSafeFallbackAndVersionDegrade(){
        Resolution def=resolver.resolve("default.hh.test",EntryMode.DEFAULT,null,"browser-1",null,NOW);
        assertEquals("DEFAULT",def.source()); assertEquals("default",def.brandId()); assertTrue(def.formAvailable()); assertTrue(def.validationAvailable());
        assertFalse(def.credentialsExposed());
        String html=resolver.renderLoginPage(def);
        assertTrue(html.contains("data-auth=\"PASSWORD\""));
        assertFalse(html.contains("value=\"secret\""));
        // 两个新浏览器首次访问各自出现正确品牌，互不串品牌；再次访问无共享会话残留
        Resolution a=resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","browser-A",res("t1",2,true,"tpl-approved",assets,true,rules,"MFA",NOW.plusSeconds(3600)),NOW);
        Resolution b=resolver.resolve("custom.hh.test",EntryMode.CUSTOM,"tenant-b","browser-B",res("t2",1,true,"tpl-approved",assets,true,rules,"SSO_MFA",NOW.plusSeconds(3600)),NOW);
        assertEquals("tenant-a",a.brandId()); assertEquals("THEME",a.source()); assertFalse(a.safeFallback()); assertEquals("#00aa88",a.primaryColor());
        assertEquals("tenant-b",b.brandId()); assertEquals("CUSTOM",b.source()); assertFalse(b.safeFallback());
        Resolution aAgain=resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","browser-C",res("t1",2,true,"tpl-approved",assets,true,rules,"MFA",NOW.plusSeconds(3600)),NOW);
        assertEquals("tenant-a",aAgain.brandId());
        // 主题资源缺失 → 安全默认样式，表单与验证仍可用
        Resolution missing=resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","browser-A",null,NOW);
        assertTrue(missing.safeFallback()); assertEquals("THEME_RESOURCE_MISSING",missing.fallbackReason()); assertEquals("default",missing.brandId());
        assertTrue(missing.formAvailable()); assertTrue(missing.validationAvailable());
        Resolution missingAsset=resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","browser-A",res("t1",2,true,"tpl-approved",Map.of("css","x"),true,rules,"MFA",NOW.plusSeconds(3600)),NOW);
        assertEquals("THEME_RESOURCE_MISSING",missingAsset.fallbackReason()); assertTrue(missingAsset.formAvailable());
        // 过期、版本冲突、旧版本回退、错误入口、主题不匹配 → 安全降级
        assertEquals("THEME_EXPIRED",resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","browser-A",res("t1",2,true,"tpl-approved",assets,true,rules,"MFA",NOW),NOW).fallbackReason());
        assertEquals("VERSION_CONFLICT",resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","browser-A",res("t1",3,true,"tpl-approved",assets,true,rules,"MFA",NOW.plusSeconds(3600)),NOW).fallbackReason());
        assertEquals("OLD_VERSION_ROLLBACK",resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","browser-A",res("t1",1,true,"tpl-approved",assets,true,rules,"MFA",NOW.plusSeconds(3600)),NOW).fallbackReason());
        Resolution wrong=resolver.resolve("default.hh.test",EntryMode.THEME,"tenant-a","browser-A",res("t1",2,true,"tpl-approved",assets,true,rules,"MFA",NOW.plusSeconds(3600)),NOW);
        assertTrue(wrong.safeFallback()); assertEquals("WRONG_ENTRY",wrong.fallbackReason()); assertTrue(wrong.formAvailable());
        assertEquals("THEME_MISMATCH",resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","browser-A",res("other",2,true,"tpl-approved",assets,true,rules,"MFA",NOW.plusSeconds(3600)),NOW).fallbackReason());
    }
    @Test void ac02UntrustedTenantExternalScriptUnapprovedTemplateAndAuthDowngradeRejected(){
        ThemeResource valid=res("t1",2,true,"tpl-approved",assets,true,rules,"MFA",NOW.plusSeconds(3600));
        assertReason("UNTRUSTED_TENANT",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"evil-tenant","b",valid,NOW));
        assertReason("UNTRUSTED_TENANT",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-b","b",valid,NOW));
        ThemeResource remoteCss=res("t1",2,true,"tpl-approved",Map.of("css","@import url(https://evil.test/a.css)","logo","l.svg"),true,rules,"MFA",NOW.plusSeconds(3600));
        assertReason("EXTERNAL_SCRIPT_REJECTED",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",remoteCss,NOW));
        ThemeResource remoteTpl=res("t1",2,true,"https://evil.test/tpl.html",assets,true,rules,"MFA",NOW.plusSeconds(3600));
        assertReason("EXTERNAL_SCRIPT_REJECTED",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",remoteTpl,NOW));
        ThemeResource script=res("t1",2,true,"tpl-approved",Map.of("css","x{}","logo","javascript:alert(1)"),true,rules,"MFA",NOW.plusSeconds(3600));
        assertReason("EXTERNAL_SCRIPT_REJECTED",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",script,NOW));
        ThemeResource unapproved=res("t1",2,false,"tpl-approved",assets,true,rules,"MFA",NOW.plusSeconds(3600));
        assertReason("TEMPLATE_NOT_APPROVED",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",unapproved,NOW));
        ThemeResource unknownTpl=res("t1",2,true,"tpl-unapproved",assets,true,rules,"MFA",NOW.plusSeconds(3600));
        assertReason("TEMPLATE_NOT_APPROVED",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",unknownTpl,NOW));
        // 主题不得降低认证要求（认证等级、关闭表单、清空验证规则）
        ThemeResource lowerAuth=res("t1",2,true,"tpl-approved",assets,true,rules,"PASSWORD",NOW.plusSeconds(3600));
        assertReason("AUTH_REQUIREMENT_DOWNGRADE_REJECTED",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",lowerAuth,NOW));
        ThemeResource noForm=res("t1",2,true,"tpl-approved",assets,false,rules,"MFA",NOW.plusSeconds(3600));
        assertReason("AUTH_REQUIREMENT_DOWNGRADE_REJECTED",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",noForm,NOW));
        ThemeResource noRules=res("t1",2,true,"tpl-approved",assets,true,Map.of(),"MFA",NOW.plusSeconds(3600));
        assertReason("AUTH_REQUIREMENT_DOWNGRADE_REJECTED",()->resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",noRules,NOW));
        Resolution ok=resolver.resolve("theme.hh.test",EntryMode.THEME,"tenant-a","b",valid,NOW);
        assertEquals("MFA",ok.authLevel()); assertTrue(ok.formAvailable());
    }
}
