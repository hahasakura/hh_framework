package hh.bootstrap.application;

import static org.junit.jupiter.api.Assertions.*;
import hh.bootstrap.application.InstallationActivation.ActivationException;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class InstallationActivationTest {
    private static final Instant T0=Instant.parse("2027-01-01T00:00:00Z");
    private InstallationActivation app;
    @BeforeEach void setUp(){ app=new InstallationActivation(); }
    private static void assertReason(String expected, Runnable call){ try{ call.run(); }catch(ActivationException e){ assertEquals(expected,e.reason()); return; } throw new AssertionError("expected "+expected); }
    @Test void ac01MfaExpiredReplayStepUpShiftEndAndInternalServiceOps() throws Exception {
        String cid=app.createMfaChallenge("admin-1","123456",T0,Duration.ofSeconds(30));
        assertTrue(app.verifyMfa(cid,"123456",T0.plusSeconds(1)));
        assertReason("MFA_REPLAY",()->app.verifyMfa(cid,"123456",T0.plusSeconds(2)));
        String expired=app.createMfaChallenge("admin-1","654321",T0,Duration.ofSeconds(5));
        assertReason("MFA_EXPIRED",()->app.verifyMfa(expired,"654321",T0.plusSeconds(5)));
        String sid=app.createSession("admin-1","day","rt-a");
        assertReason("STEP_UP_REQUIRED",()->app.requireHighSecurity("admin-1",sid,"day",false));
        assertEquals("ALLOW",app.requireHighSecurity("admin-1",sid,"day",true));
        assertReason("SHIFT_ENDED",()->app.requireHighSecurity("admin-1",sid,"next",true));
        app.authorizeInternalOp("users.provision");
        assertReason("FORBIDDEN_INTERNAL_OP",()->app.internalAuthorize("service","svc-1","unknown.op",T0));
        assertEquals("ALLOW",app.internalAuthorize("service","svc-1","users.provision",T0));
    }
    @Test void ac02V3A06TwoReplicasConcurrentRefreshOnceReuseRevokesFamilyAuditOtherUserSafe() throws Exception {
        app.createSession("u1","day","rt-u1"); app.createSession("u2","day","rt-u2");
        ExecutorService pool=Executors.newFixedThreadPool(2);
        List<Future<String>> fs=new ArrayList<>();
        for(int i=0;i<2;i++){ fs.add(pool.submit(()->app.refresh("rt-u1",T0.plusSeconds(1)))); }
        int ok=0; String newToken=null;
        for(Future<String> f:fs){ try{ newToken=f.get(); ok++; }catch(Exception ignored){} }
        pool.shutdown();
        assertEquals(1,ok); assertNotNull(newToken);
        // 重用已失效旧刷新令牌：整族撤销、旧会话被拒、有审计、其他用户会话不受影响
        assertReason("TOKEN_REUSED",()->app.refresh("rt-u1",T0.plusSeconds(2)));
        assertFalse(app.refreshAllowedForUser("u1"));
        assertTrue(app.audits().stream().anyMatch(a->a.contains("REUSED_REFRESH_TOKEN:u1")));
        assertTrue(app.refreshAllowedForUser("u2"));
        String u2next=app.refresh("rt-u2",T0.plusSeconds(3));
        assertTrue(u2next.startsWith("rt-u2-"));
        assertTrue(app.refresh(u2next,T0.plusSeconds(4)).startsWith("rt-u2-"));
    }
    @Test void ac03MachineCannotOpenUserPageUserTokenCannotInternalAndRevokeBlocksCalls(){
        app.authorizeInternalOp("users.provision");
        assertReason("MACHINE_CANNOT_OPEN_USER_PAGE",()->app.openUserPage("service","svc-token",T0));
        assertEquals("USER_PAGE",app.openUserPage("user","user-token",T0));
        assertReason("USER_TOKEN_CANNOT_REPLACE_INTERNAL",()->app.internalAuthorize("user","user-token","users.provision",T0));
        String svc=app.internalAuthorize("service","svc-token","users.provision",T0); assertEquals("ALLOW",svc);
        app.revokeToken("svc-token"); app.revokeToken("user-token");
        assertReason("REVOKED",()->app.internalAuthorize("service","svc-token","users.provision",T0));
        assertReason("REVOKED",()->app.openUserPage("user","user-token",T0));
    }
    @Test void ac04V3D05ConcurrentActivationOnceExpiredReplayUpgradeNoSecondAdminBootstrapClosedNoReusableCredential() throws Exception {
        String token=app.beginActivation(T0,Duration.ofSeconds(30));
        ExecutorService pool=Executors.newFixedThreadPool(2);
        List<Future<String>> fs=new ArrayList<>();
        for(int i=0;i<2;i++){ final String admin="root-"+i; fs.add(pool.submit(()->app.activate(token,admin,T0.plusSeconds(1)))); }
        int ok=0;
        for(Future<String> f:fs){ try{ f.get(); ok++; }catch(Exception ignored){} }
        pool.shutdown();
        assertEquals(1,ok); assertNotNull(app.adminName());
        assertFalse(app.bootstrapAvailable());
        assertReason("SECOND_ADMIN_FORBIDDEN",()->app.activate(token,"root-x",T0.plusSeconds(2)));
        assertReason("BOOTSTRAP_CLOSED",()->app.beginActivation(T0.plusSeconds(3),Duration.ofSeconds(30)));
        // 过期不留下可重复领取的高权凭证
        InstallationActivation fresh=new InstallationActivation();
        String expired=fresh.beginActivation(T0,Duration.ofSeconds(5));
        assertReason("ACTIVATION_EXPIRED",()->fresh.activate(expired,"root",T0.plusSeconds(6)));
        assertReason("ACTIVATION_REPLAYED",()->fresh.activate(expired,"root",T0.plusSeconds(7)));
        assertTrue(fresh.bootstrapAvailable());
        assertTrue(fresh.activationFailures().contains("EXPIRED"));
    }
}
