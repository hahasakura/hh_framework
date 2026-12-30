package hh.contracts;

public interface Probe {
    record Status(String status, String request_id) {}
    record Version(String version, String digest, String request_id) {}
    record Error(String code, String request_id, String message, boolean retryable) {}
}
