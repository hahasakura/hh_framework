package hh.boot.identity;

import hh.directory.application.DirectoryService;
import java.time.Instant;
import java.util.Optional;
import java.util.Set;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.CrossOrigin;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 会话与权限查询 API（供前端 SDK 接入真实 IAM 数据）：GET /v1/session 返回当前同源会话与 CSRF 令牌，
 * GET /v1/permissions/me 汇总成员在 iam_grants 中当前生效的权限集合。
 */
@RestController
@CrossOrigin(originPatterns = "https://*.hahasakura.com", allowCredentials = "true")
public class IamSessionApiController {
    private final IamPortalSession sessions;
    private final IamDirectoryConsole directory;
    private final IamGrantStore grants;

    public IamSessionApiController(IamPortalSession sessions, IamDirectoryConsole directory, IamGrantStore grants) {
        this.sessions = sessions;
        this.directory = directory;
        this.grants = grants;
    }

    @GetMapping("/v1/session")
    public ResponseEntity<String> session(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken) {
        Optional<IamPortalSession.PortalSession> session = sessions.validate(sessionToken, Instant.now());
        if (session.isEmpty()) {
            return json(401, "{\"authenticated\":false}");
        }
        IamPortalSession.PortalSession current = session.get();
        String csrf = IamAuthController.csrfToken(sessionToken);
        return json(200, "{\"authenticated\":true,\"pool_id\":\"" + esc(current.poolId())
                + "\",\"user_id\":\"" + esc(current.principalId()) + "\",\"display_name\":\""
                + esc(current.displayName()) + "\",\"expires_at\":\"" + current.expiresAt()
                + "\",\"csrf\":\"" + esc(csrf) + "\"}");
    }

    @GetMapping("/v1/permissions/me")
    public ResponseEntity<String> permissions(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken) {
        Optional<IamPortalSession.PortalSession> session = sessions.validate(sessionToken, Instant.now());
        if (session.isEmpty()) {
            return json(401, "{\"error\":\"unauthenticated\"}");
        }
        IamPortalSession.PortalSession current = session.get();
        String memberId = "";
        for (DirectoryService.MemberView member : directory.members(IamDirectoryConsole.DEMO_TENANT)) {
            if (member.poolId().equals(current.poolId()) && member.principalId().equals(current.principalId())) {
                memberId = member.memberId();
                break;
            }
        }
        Set<String> actions = memberId.isBlank() ? Set.of()
                : grants.permissionsFor(IamDirectoryConsole.DEMO_TENANT, memberId);
        StringBuilder out = new StringBuilder("{\"pool_id\":\"").append(esc(current.poolId()))
                .append("\",\"user_id\":\"").append(esc(current.principalId()))
                .append("\",\"member_id\":\"").append(esc(memberId)).append("\",\"actions\":[");
        boolean first = true;
        for (String action : actions) {
            if (!first) {
                out.append(',');
            }
            first = false;
            out.append('"').append(esc(action)).append('"');
        }
        out.append("],\"revision\":1}");
        return json(200, out.toString());
    }

    private static ResponseEntity<String> json(int status, String body) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).body(body);
    }

    private static String esc(String value) {
        if (value == null) {
            return "";
        }
        return value.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n");
    }
}
