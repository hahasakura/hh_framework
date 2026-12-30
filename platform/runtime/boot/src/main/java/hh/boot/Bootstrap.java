package hh.boot;

import hh.contracts.Probe;
import hh.core.Budgets;
import hh.observability.Requests;
import jakarta.servlet.http.*;
import org.slf4j.MDC;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.availability.*;
import org.springframework.boot.system.ApplicationHome;
import org.springframework.boot.webmvc.error.ErrorController;
import org.springframework.context.annotation.Bean;
import org.springframework.web.bind.annotation.*;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;

@SpringBootApplication
public class Bootstrap {
    public static void main(String[] args) {
        SpringApplication.run(Bootstrap.class, args);
    }

    final AtomicBoolean ready = new AtomicBoolean(true);

    @Bean Requests requests() { return new Requests(); }

    @Bean Budgets budgets(@Value("${hh.replicas:1}") int replicas,
                          @Value("${hh.connections:32}") int total,
                          @Value("${hh.operations:4}") int reserve) {
        return new Budgets(replicas, total, reserve);
    }

    private static String revision(String configured) throws Exception {
        if (configured.matches("[0-9a-f]{6,64}")) return configured;
        if (!configured.isEmpty()) throw new IllegalArgumentException("invalid revision");
        var jar = new ApplicationHome(Bootstrap.class).getSource();
        if (jar == null || !jar.isFile()) throw new IllegalStateException("revision required");
        var digest = MessageDigest.getInstance("SHA-256");
        try (var input = new DigestInputStream(Files.newInputStream(jar.toPath()), digest)) {
            input.transferTo(OutputStream.nullOutputStream());
        }
        return HexFormat.of().formatHex(digest.digest());
    }

    @RestController
    static class Probes implements ErrorController {
        private final Bootstrap boot;
        private final Requests requests;
        private final ApplicationAvailability availability;
        private final String probe;
        private final String digest;
        private final boolean dependencyReady;

        Probes(Bootstrap boot, Requests requests, ApplicationAvailability availability,
               @Value("${hh.probe:}") String probe, @Value("${hh.revision:}") String configured,
               @Value("${hh.dependency-ready:true}") boolean dependencyReady) throws Exception {
            this.boot = boot;
            this.requests = requests;
            this.availability = availability;
            this.probe = probe;
            this.digest = revision(configured);
            this.dependencyReady = dependencyReady;
        }

        @RequestMapping({"/v1/health/live", "/v1/health/ready", "/v1/version", "/error"})
        Object respond(HttpServletRequest req, HttpServletResponse res) {
            String id = UUID.randomUUID().toString();
            String trace = UUID.randomUUID().toString().replace("-", "");
            long start = System.nanoTime();
            try (var requestScope = MDC.putCloseable("requestId", id);
                 var traceScope = MDC.putCloseable("traceId", trace)) {
                res.setHeader("X-Request-Id", id);
                res.setHeader("X-Trace-Id", trace);
                res.setHeader("Cache-Control", "no-store");
                Object body;
                try {
                    body = resolve(req, res, id);
                } catch (RuntimeException e) {
                    body = error(res, 503, "UNAVAILABLE", id);
                }
                requests.finish(body instanceof Probe.Error failure ? failure.code() : "OK", start);
                return body;
            }
        }

        private Object resolve(HttpServletRequest req, HttpServletResponse res, String id) {
            if (req.getRequestURI().equals("/error")) return error(res, 404, "NOT_VISIBLE", id);
            if (probe.isBlank()) return error(res, 503, "UNAVAILABLE", id);
            var refs = Collections.list(req.getHeaders("X-Probe-Ref"));
            if (refs.size() != 1 || !MessageDigest.isEqual(probe.getBytes(StandardCharsets.UTF_8),
                    refs.getFirst().getBytes(StandardCharsets.UTF_8))) return error(res, 403, "DENIED", id);
            if (!"GET".equals(req.getMethod()) || req.getQueryString() != null
                    || req.getContentLengthLong() > 0 || req.getHeader("Transfer-Encoding") != null)
                return error(res, 400, "INVALID_INPUT", id);
            return switch (req.getRequestURI()) {
                case "/v1/health/live" -> availability.getLivenessState() == LivenessState.CORRECT
                    ? new Probe.Status("UP", id) : error(res, 503, "UNAVAILABLE", id);
                case "/v1/health/ready" -> boot.ready.get() && dependencyReady &&
                        availability.getReadinessState() == ReadinessState.ACCEPTING_TRAFFIC
                    ? new Probe.Status("READY", id) : error(res, 503, "UNAVAILABLE", id);
                case "/v1/version" -> new Probe.Version(Optional.ofNullable(
                    Bootstrap.class.getPackage().getImplementationVersion()).orElse("0.1.0"), digest, id);
                default -> error(res, 404, "NOT_VISIBLE", id);
            };
        }

        private Probe.Error error(HttpServletResponse response, int status, String code, String id) {
            response.setStatus(status);
            return new Probe.Error(code, id, code, status == 503);
        }
    }
}
