package hh.observability;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.slf4j.*;
import java.util.Map;
import java.util.concurrent.*;

public final class Requests {
    private static final Logger LOG = LoggerFactory.getLogger(Requests.class);
    public final SimpleMeterRegistry metrics = new SimpleMeterRegistry();

    public void finish(String result, long start) {
        long nanos = System.nanoTime() - start;
        metrics.timer("hh.requests", "module", "boot", "result", result).record(nanos, TimeUnit.NANOSECONDS);
        LOG.info("requestId={} traceId={} module=boot result={} durationUs={}",
            MDC.get("requestId"), MDC.get("traceId"), result, nanos / 1000);
    }

    private static void restore(Map<String,String> values) {
        if (values == null) MDC.clear();
        else MDC.setContextMap(values);
    }

    public static <T> Callable<T> wrap(Callable<T> work) {
        var context = MDC.getCopyOfContextMap();
        return () -> {
            var previous = MDC.getCopyOfContextMap();
            try { restore(context); return work.call(); }
            finally { restore(previous); }
        };
    }
}
