package hh.gateway.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.gateway.domain.CallerGrant.AccessRequest;
import hh.gateway.domain.CallerGrant.ActorType;
import hh.gateway.domain.CallerGrant.Decision;
import hh.gateway.domain.CallerGrant.Delegation;
import hh.gateway.domain.CallerGrant.Grant;
import hh.gateway.domain.CallerGrant.QuotaPolicy;
import hh.gateway.domain.CallerGrant.Visibility;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class CallerGrantTest {
    private static final Instant T0=Instant.parse("2027-01-01T00:00:00Z");
    private CallerGrant auth;
    @BeforeEach void setUp(){
        auth=new CallerGrant();
        auth.registerGrant(new Grant("caller-a",ActorType.MACHINE,Set.of("prod-a"),Map.of("prod-a",Set.of("read","sync")),"rev-1",true));
        auth.registerGrant(new Grant("public-1",ActorType.PUBLIC_CLIENT,Set.of("prod-a"),Map.of("prod-a",Set.of("read")),"rev-1",true));
        auth.registerDelegation(new Delegation("del-ok","caller-a","user-1","prod-a",Set.of("sync"),T0.plus(Duration.ofHours(1)),true));
        auth.registerDelegation(new Delegation("del-expired","caller-a","user-1","prod-a",Set.of("sync"),T0.minusSeconds(1),true));
    }
    private AccessRequest req(String caller,ActorType type,String product,String scope,Visibility vis,boolean ext,boolean via,String del,String rev,Set<String> creds,Map<String,String> headers,String action,QuotaPolicy q,int used,Instant now){
        return new AccessRequest(caller,type,product,scope,vis,ext,via,del,rev,creds,headers,action,q,used,now);
    }
    @Test void ac01Test069Ac01CallerReadsOnlyAuthorizedProductScopeAndQuotaRecognizedRecoverable(){
        Instant now=T0.plusSeconds(60);
        Decision ok=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertTrue(ok.allowed()); assertEquals("ALLOWED",ok.reason());
        // 授权产品范围外拒绝
        Decision otherProduct=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-b","read",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertFalse(otherProduct.allowed()); assertEquals("PRODUCT_NOT_SUBSCRIBED",otherProduct.reason());
        // 超出授权 scope 拒绝
        Decision overScope=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","delete",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertFalse(overScope.allowed()); assertEquals("OUT_OF_SCOPE",overScope.reason());
        // 超过测试配额可识别且按策略窗口恢复
        QuotaPolicy quota=new QuotaPolicy(2,T0,Duration.ofMinutes(10),true);
        Decision exceeded=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",quota,2,now));
        assertFalse(exceeded.allowed()); assertEquals("QUOTA_EXCEEDED",exceeded.reason()); assertTrue(exceeded.recoverable());
        assertEquals(T0.plus(Duration.ofMinutes(10)),exceeded.retryAt());
        // 窗口结束后按策略恢复
        Decision recovered=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",quota,2,T0.plus(Duration.ofMinutes(11))));
        assertTrue(recovered.allowed()); assertEquals("QUOTA_RECOVERED",recovered.reason());
    }
    @Test void ac02Test069Ac02V3A07MachineNoInteractiveLoginOrPkcePublicClientNoMachineGrantDelegationRequiredNoFallback(){
        Instant now=T0.plusSeconds(60);
        // 机器调用不触发交互登录或 PKCE
        Decision m=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertTrue(m.allowed()); assertFalse(m.requiresInteractiveLogin()); assertFalse(m.pkceRequired());
        // 公共客户端不能取得机器授权
        Decision p=auth.authorize(req("public-1",ActorType.PUBLIC_CLIENT,"prod-a","read",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("public"),Map.of(),"machine",null,0,now));
        assertFalse(p.allowed()); assertEquals("PUBLIC_CLIENT_MACHINE_FORBIDDEN",p.reason());
        // 代表用户的操作缺少委托拒绝，不回退到机器/服务身份
        Decision noDel=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","sync",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"user",null,0,now));
        assertFalse(noDel.allowed()); assertEquals("DELEGATION_REQUIRED",noDel.reason());
        Decision expiredDel=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","sync",Visibility.EXTERNAL,true,true,"del-expired","rev-1",Set.of("machine"),Map.of(),"user",null,0,now));
        assertFalse(expiredDel.allowed()); assertEquals("DELEGATION_REQUIRED",expiredDel.reason());
        // 有效委托允许代表用户操作
        Decision okDel=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","sync",Visibility.EXTERNAL,true,true,"del-ok","rev-1",Set.of("machine"),Map.of(),"user",null,0,now));
        assertTrue(okDel.allowed()); assertFalse(okDel.requiresInteractiveLogin());
    }
    @Test void ac03Test069Ac03UnsubscribedRevokedOutOfScopeAndDirectBypassCannotRead(){
        Instant now=T0.plusSeconds(60);
        // 未开通产品
        Decision unsub=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-unsub","read",Visibility.EXTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertEquals("PRODUCT_NOT_SUBSCRIBED",unsub.reason());
        // 撤权
        auth.revoke("caller-a","rev-2");
        Decision revoked=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,true,null,"rev-2",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertFalse(revoked.allowed()); assertEquals("CALLER_REVOKED",revoked.reason());
        // 超范围（重新授权后验证 scope 限制仍在）
        auth.registerGrant(new Grant("caller-a",ActorType.MACHINE,Set.of("prod-a"),Map.of("prod-a",Set.of("read")),"rev-3",true));
        Decision scope=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","sync",Visibility.EXTERNAL,true,true,null,"rev-3",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertFalse(scope.allowed()); assertEquals("OUT_OF_SCOPE",scope.reason());
        // 越过网关直接调用
        Decision direct=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,false,null,"rev-3",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertFalse(direct.allowed()); assertEquals("GATEWAY_REQUIRED",direct.reason());
    }
    @Test void ac04Test069Ac04InternalActionExternalRejectedCredentialMixingStaleRevocationAndForgedHeadersRejected(){
        Instant now=T0.plusSeconds(60);
        // 外部入口调用内部动作拒绝
        Decision internalExt=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.INTERNAL,true,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertFalse(internalExt.allowed()); assertEquals("INTERNAL_ACTION_FORBIDDEN",internalExt.reason());
        // 网关内部链路允许内部动作
        Decision internalOk=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.INTERNAL,false,true,null,"rev-1",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertTrue(internalOk.allowed());
        // 用户与机器凭证混用拒绝
        Decision mixed=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,true,"del-ok","rev-1",Set.of("user","machine"),Map.of(),"user",null,0,now));
        assertFalse(mixed.allowed()); assertEquals("CREDENTIAL_MIXING_FORBIDDEN",mixed.reason());
        // 旧撤销版本拒绝
        Decision stale=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,true,null,"rev-old",Set.of("machine"),Map.of(),"machine",null,0,now));
        assertFalse(stale.allowed()); assertEquals("STALE_REVOCATION_VERSION",stale.reason());
        // 伪造转发头拒绝
        Decision forged=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,false,null,"rev-1",Set.of("machine"),Map.of("X-Forwarded-User","admin"),"machine",null,0,now));
        assertFalse(forged.allowed()); assertEquals("FORGED_FORWARD_HEADER",forged.reason());
        Decision forgedGw=auth.authorize(req("caller-a",ActorType.MACHINE,"prod-a","read",Visibility.EXTERNAL,true,false,null,"rev-1",Set.of("machine"),Map.of("X-Gateway-Caller","admin"),"machine",null,0,now));
        assertFalse(forgedGw.allowed()); assertEquals("FORGED_FORWARD_HEADER",forgedGw.reason());
    }
}
