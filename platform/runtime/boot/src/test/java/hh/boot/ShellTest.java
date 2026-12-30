package hh.boot;

import tools.jackson.databind.json.JsonMapper;
import hh.core.Budgets;
import hh.observability.Requests;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.boot.test.web.server.LocalServerPort;
import java.net.URI;
import java.net.http.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
    properties = {"hh.probe=fixture-only-secret", "hh.revision=abc123", "server.address=127.0.0.1"})
@ExtendWith(OutputCaptureExtension.class)
class ShellTest {
    @LocalServerPort int port;
    @Autowired Bootstrap boot;
    @Autowired Requests requests;
    final JsonMapper mapper = JsonMapper.builder().build();

    HttpResponse<String> get(String path, String probe) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/v1/" + path))
            .timeout(java.time.Duration.ofSeconds(5)).header("X-Probe-Ref", probe)
            .header("Authorization", "Bearer fake-private-token").build();
        try (var client = HttpClient.newHttpClient()) {
            return client.send(request, HttpResponse.BodyHandlers.ofString());
        }
    }

    @Test void AC01_probes(CapturedOutput log) throws Exception {
        for (String path : new String[]{"health/live", "health/ready", "version"}) {
            var r = get(path, "fixture-only-secret");
            assertEquals(200, r.statusCode());
            var json = mapper.readTree(r.body());
            String id = r.headers().firstValue("X-Request-Id").orElseThrow();
            assertEquals(id, json.get("request_id").asText());
            assertTrue(log.getAll().contains(id));
            if (path.equals("version")) {
                assertEquals("abc123", json.get("digest").asText());
                assertEquals("0.1.0", json.get("version").asText());
            } else assertEquals(path.endsWith("live") ? "UP" : "READY", json.get("status").asText());
        }
    }

    @Test void AC02_dependency() throws Exception {
        boot.ready.set(false);
        try {
            assertEquals(503, get("health/ready", "fixture-only-secret").statusCode());
            assertEquals(200, get("health/live", "fixture-only-secret").statusCode());
        } finally { boot.ready.set(true); }
    }

    @Test void AC02_access() throws Exception {
        assertEquals(403, get("version", "wrong").statusCode());
        assertEquals(404, get("unknown", "fixture-only-secret").statusCode());
    }

    @Test void AC03_failure(CapturedOutput log) throws Exception {
        var r = get("health/live?token=fake-private-token", "fixture-only-secret");
        assertEquals(400, r.statusCode());
        assertEquals("INVALID_INPUT", mapper.readTree(r.body()).get("code").asText());
        String trace = r.headers().firstValue("X-Trace-Id").orElseThrow();
        assertTrue(log.getAll().lines().anyMatch(s -> s.contains(trace) && s.contains("INVALID_INPUT")));
        for (String secret : new String[]{"fake-private-token", "fixture-only-secret", "Exception", "stackTrace"})
            assertFalse((log.getAll() + r.body()).contains(secret));
        assertFalse(requests.metrics.getMeters().isEmpty());
        requests.metrics.getMeters().forEach(m -> m.getId().getTags().forEach(t ->
            assertTrue(java.util.Set.of("module", "result").contains(t.getKey()))));
    }

    @Test void EC331_capacity() {
        assertThrows(IllegalArgumentException.class, () -> new Budgets(3, 5, 1));
        assertThrows(IllegalArgumentException.class, () -> new Budgets(2, 27, 4));
        assertThrows(IllegalArgumentException.class, () -> new Budgets(0, 32, 4));
        assertThrows(IllegalArgumentException.class, () -> new Budgets(1, 32, 0));
        try (var one = new Budgets(1, 16, 4)) {
            assertEquals(12, one.connections());
            assertEquals(4, one.iamThreads());
        }
        try (var pools = new Budgets(2, 32, 4)) {
            assertEquals(24, pools.connections());
            assertEquals(4, pools.iamThreads());
        }
    }

    @Test void EC331_saturation() throws Exception {
        try (var pools = new Budgets(1, 32, 4)) {
            var started = new CountDownLatch(1);
            var release = new CountDownLatch(1);
            var first = pools.submit("export", () -> { started.countDown(); release.await(); return 1; });
            assertTrue(started.await(2, TimeUnit.SECONDS));
            var queued = pools.submit("export", () -> 2);
            assertThrows(RejectedExecutionException.class, () -> pools.submit("export", () -> 3));
            assertEquals(4, pools.submit("iam", () -> 4).get(1, TimeUnit.SECONDS));
            release.countDown();
            assertEquals(1, first.get(1, TimeUnit.SECONDS));
            assertEquals(2, queued.get(1, TimeUnit.SECONDS));
        }
    }

    @Test void EC331_timeoutAndContext() throws Exception {
        try (var pools = new Budgets(1, 32, 4)) {
            assertThrows(TimeoutException.class, () -> pools.call("export", () -> {Thread.sleep(5000); return 1;}));
            assertEquals(7, pools.call("export", () -> 7));
            assertEquals(4, pools.call("iam", () -> 4));
            org.slf4j.MDC.put("traceId", "trace-sample");
            try {
                var async = Requests.wrap(() -> org.slf4j.MDC.get("traceId"));
                assertEquals("trace-sample", pools.call("export", async));
                assertNull(pools.call("export", () -> org.slf4j.MDC.get("traceId")));
            } finally { org.slf4j.MDC.clear(); }
        }
    }
}
