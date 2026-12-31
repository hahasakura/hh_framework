package hh.migrate;

import hh.database.api.MigrationSupport;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;

/** K07 versioned migration runner: target, migration_ver, deadline -> detailed migration_receipt. */
public final class Main {
    private static final String MARKER = "HH_MIGRATION_RECEIPT ";

    private Main() {}

    public static void main(String[] args) {
        long start = System.nanoTime();
        int code;
        try {
            code = run(args, start);
        } catch (Throwable error) {
            long elapsed = (System.nanoTime() - start) / 1_000_000L;
            String message = safe(error.getClass().getSimpleName() + ": " + String.valueOf(error.getMessage()));
            String receipt = receipt("failed", argValue(args, "schema", ""), argValue(args, "target", "latest"),
                    null, 0, List.of(), null, "RUNNER_ERROR", message, toInt(argValue(args, "deadline-seconds", "120"), 120), elapsed);
            System.out.println(MARKER + receipt);
            System.err.println("K07 migration runner error: " + message);
            code = 2;
        }
        System.exit(code);
    }

    private static int run(String[] args, long start) throws Exception {
        String schema = argValue(args, "schema", "");
        String target = argValue(args, "target", "latest");
        String locations = argValue(args, "locations", "/migrations");
        int deadlineSeconds = toInt(argValue(args, "deadline-seconds", "120"), 120);
        if (!schema.matches("[a-z_][a-z0-9_]*")) throw new IllegalArgumentException("invalid schema");
        if (deadlineSeconds < 1) throw new IllegalArgumentException("invalid deadline");
        String url = System.getenv("DATABASE_URL");
        if (url == null || url.isBlank()) throw new IllegalStateException("DATABASE_URL missing");
        URI uri = URI.create(url);
        String user = "";
        String password = "";
        if (uri.getRawUserInfo() != null) {
            String[] pair = uri.getRawUserInfo().split(":", 2);
            user = URLDecoder.decode(pair[0], StandardCharsets.UTF_8);
            if (pair.length > 1) password = URLDecoder.decode(pair[1], StandardCharsets.UTF_8);
        }
        String host = uri.getHost();
        int port = uri.getPort() < 0 ? 5432 : uri.getPort();
        String path = uri.getPath() == null || uri.getPath().isBlank() ? "/" : uri.getPath();
        String jdbc = "jdbc:postgresql://" + host + ":" + port + path;
        String targetArg = ("latest".equalsIgnoreCase(target) || target.isBlank()) ? null : target;
        try {
            MigrationSupport.MigrationResult result = MigrationSupport.migrate(jdbc, user, password, schema, locations, targetArg);
            List<Map<String, Object>> history = history(jdbc, user, password, schema);
            long elapsed = (System.nanoTime() - start) / 1_000_000L;
            String receipt = receipt("succeeded", schema, target, currentVersion(history), result.applied(), history,
                    null, "OK", null, deadlineSeconds, elapsed);
            System.out.println(MARKER + receipt);
            return 0;
        } catch (Throwable failure) {
            long elapsed = (System.nanoTime() - start) / 1_000_000L;
            List<Map<String, Object>> history = List.of();
            try {
                history = history(jdbc, user, password, schema);
            } catch (Throwable ignored) {
                // history table may not exist before the first successful migration
            }
            String current = currentVersion(history);
            String message = safe(String.valueOf(failure.getMessage()));
            String lower = message.toLowerCase();
            String errorCode = elapsed > deadlineSeconds * 1000L ? "DEADLINE_EXCEEDED"
                    : lower.contains("checksum mismatch") ? "CHECKSUM_MISMATCH" : "MIGRATION_FAILED";
            String failedVersion = pickPending(locations, current, targetArg);
            if ("CHECKSUM_MISMATCH".equals(errorCode)) {
                Matcher m = Pattern.compile("(?i)version\\s+([0-9][0-9._]*)").matcher(message);
                if (m.find()) failedVersion = m.group(1);
            }
            if (failedVersion == null) {
                Matcher m = Pattern.compile("Migration\\s+V([0-9][0-9._]*)__").matcher(message);
                if (m.find()) failedVersion = m.group(1).replace('_', '.');
            }
            String receipt = receipt("failed", schema, target, current, 0, history, failedVersion,
                    errorCode, message, deadlineSeconds, elapsed);
            System.out.println(MARKER + receipt);
            System.err.println("K07 migration failed: " + errorCode + " failedVersion=" + failedVersion);
            return 1;
        }
    }

    private static List<Map<String, Object>> history(String jdbc, String user, String password, String schema) {
        List<Map<String, Object>> rows = new ArrayList<>();
        String sql = "SELECT installed_rank, version, description, script, checksum, success FROM \"" + schema
                + "\".\"flyway_schema_history\" ORDER BY installed_rank";
        try (Connection connection = DriverManager.getConnection(jdbc, user, password);
             Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery(sql)) {
            while (rs.next()) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("rank", rs.getInt("installed_rank"));
                row.put("version", rs.getString("version"));
                row.put("description", rs.getString("description"));
                row.put("script", rs.getString("script"));
                Object checksum = rs.getObject("checksum");
                row.put("checksum", checksum == null ? null : ((Number) checksum).intValue());
                row.put("success", rs.getBoolean("success"));
                rows.add(row);
            }
        } catch (Exception ignored) {
            return List.of();
        }
        return rows;
    }

    private static String currentVersion(List<Map<String, Object>> history) {
        String current = null;
        for (Map<String, Object> row : history) {
            Object version = row.get("version");
            if (Boolean.TRUE.equals(row.get("success")) && version != null && !String.valueOf(version).isBlank()) {
                current = String.valueOf(version);
            }
        }
        return current;
    }

    private static String pickPending(String locations, String current, String target) {
        Path dir = Path.of(locations);
        if (!Files.isDirectory(dir)) return null;
        Pattern pattern = Pattern.compile("^V([0-9][0-9._]*)__[^/]+\\.sql$");
        List<String> versions = new ArrayList<>();
        try (Stream<Path> files = Files.list(dir)) {
            files.filter(Files::isRegularFile).forEach(file -> {
                Matcher m = pattern.matcher(file.getFileName().toString());
                if (m.matches()) versions.add(m.group(1).replace('_', '.'));
            });
        } catch (Exception ignored) {
            return null;
        }
        versions.sort(Main::compareVersion);
        for (String version : versions) {
            if (current != null && compareVersion(version, current) <= 0) continue;
            if (target != null && compareVersion(version, target) > 0) continue;
            return version;
        }
        return null;
    }

    private static int compareVersion(String a, String b) {
        int[] left = vec(a);
        int[] right = vec(b);
        int size = Math.max(left.length, right.length);
        for (int i = 0; i < size; i++) {
            int x = i < left.length ? left[i] : 0;
            int y = i < right.length ? right[i] : 0;
            if (x != y) return Integer.compare(x, y);
        }
        return 0;
    }

    private static int[] vec(String version) {
        if (version == null || version.isBlank()) return new int[0];
        String[] parts = version.replace('_', '.').split("\\.");
        int[] result = new int[parts.length];
        for (int i = 0; i < parts.length; i++) {
            try {
                result[i] = Integer.parseInt(parts[i]);
            } catch (NumberFormatException error) {
                result[i] = 0;
            }
        }
        return result;
    }

    private static String argValue(String[] args, String key, String fallback) {
        for (int i = 0; i < args.length - 1; i++) {
            if (args[i].equals("--" + key)) return args[i + 1];
        }
        return fallback;
    }

    private static int toInt(String value, int fallback) {
        try {
            return Integer.parseInt(value);
        } catch (Exception error) {
            return fallback;
        }
    }

    private static String safe(String value) {
        if (value == null) return "";
        String cleaned = value.replaceAll("[\\r\\n\\t]+", " ").trim();
        return cleaned.length() > 500 ? cleaned.substring(0, 500) : cleaned;
    }

    private static String receipt(String status, String schema, String requested, String current, int applied,
                                  List<Map<String, Object>> history, String failedVersion, String errorCode,
                                  String error, int deadlineSeconds, long durationMs) {
        StringBuilder b = new StringBuilder();
        b.append("{\"task\":\"K07\",\"status\":").append(jsonStr(status));
        b.append(",\"schema\":").append(jsonStr(schema));
        b.append(",\"requestedVersion\":").append(jsonStr(requested));
        b.append(",\"currentVersion\":").append(jsonStr(current));
        b.append(",\"applied\":").append(applied);
        b.append(",\"historyRows\":").append(history.size());
        b.append(",\"history\":").append(historyJson(history));
        b.append(",\"failedVersion\":").append(jsonStr(failedVersion));
        b.append(",\"errorCode\":").append(jsonStr(errorCode));
        b.append(",\"error\":").append(jsonStr(error));
        b.append(",\"deadlineSeconds\":").append(deadlineSeconds);
        b.append(",\"durationMs\":").append(durationMs);
        b.append('}');
        return b.toString();
    }

    private static String historyJson(List<Map<String, Object>> history) {
        StringBuilder b = new StringBuilder("[");
        boolean first = true;
        for (Map<String, Object> row : history) {
            if (!first) b.append(',');
            first = false;
            b.append("{\"installedRank\":").append(row.get("rank"));
            b.append(",\"version\":").append(jsonStr((String) row.get("version")));
            b.append(",\"description\":").append(jsonStr((String) row.get("description")));
            b.append(",\"script\":").append(jsonStr((String) row.get("script")));
            Object checksum = row.get("checksum");
            b.append(",\"checksum\":").append(checksum == null ? "null" : checksum.toString());
            b.append(",\"success\":").append(Boolean.TRUE.equals(row.get("success")) ? "true" : "false");
            b.append('}');
        }
        return b.append(']').toString();
    }

    private static String jsonStr(String value) {
        if (value == null) return "null";
        StringBuilder b = new StringBuilder("\"");
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            switch (c) {
                case '"' -> b.append("\\\"");
                case '\\' -> b.append("\\\\");
                case '\n' -> b.append("\\n");
                case '\r' -> b.append("\\r");
                case '\t' -> b.append("\\t");
                default -> {
                    if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
                    else b.append(c);
                }
            }
        }
        return b.append('"').toString();
    }
}
