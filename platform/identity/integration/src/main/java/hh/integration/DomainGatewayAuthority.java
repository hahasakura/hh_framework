package hh.integration;

import hh.gateway.state.GatewayAuthority;
import hh.refresh.application.Refresh;
import hh.tokens.application.Tokens;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.PublicKey;
import java.security.spec.RSAPublicKeySpec;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;

/**
 * 集成装配的 P06 网关权威适配器：把 H07 令牌撤销/JWKS、H09 共享会话与目录/入口公开端口
 * 汇合为 {@link GatewayAuthority}，供网关只读调用；绝不直接查询上述领域私有数据库表。
 */
public final class DomainGatewayAuthority implements GatewayAuthority {

    /** 成员目录公开端口（生产实现见 {@link DirectoryMemberDirectory}）。 */
    public interface MemberDirectory {
        List<MemberView> members(String poolId, String subject);

        /** 带请求时间的权威读取：生产适配器按调用方时间判定成员/分配有效期。 */
        default List<MemberView> members(String poolId, String subject, Instant now) {
            return members(poolId, subject);
        }
    }

    /** 应用入口公开端口：由目录/应用登记领域实现按 entry_id 返回已解析入口。 */
    public interface EntryDirectory {
        EntryView entry(String entryId);
    }

    private final Tokens tokens;
    private final Refresh refresh;
    private final String poolId;
    private final MemberDirectory directory;
    private final EntryDirectory entries;

    public DomainGatewayAuthority(Tokens tokens, Refresh refresh, String poolId, MemberDirectory directory,
                                  EntryDirectory entries) {
        if (tokens == null || refresh == null || poolId == null || poolId.isBlank() || directory == null
                || entries == null) {
            throw new IllegalArgumentException("authority dependencies required");
        }
        this.tokens = tokens;
        this.refresh = refresh;
        this.poolId = poolId;
        this.directory = directory;
        this.entries = entries;
    }

    @Override
    public List<SigningKeyView> signingKeys() {
        try {
            Map<String, Object> jwks = tokens.jwks(poolId);
            List<SigningKeyView> keys = new ArrayList<>();
            Object raw = jwks.get("keys");
            if (raw instanceof List<?> list) {
                for (Object item : list) {
                    if (item instanceof Map<?, ?> key) {
                        keys.add(toKey(key));
                    }
                }
            }
            if (keys.isEmpty()) {
                throw new AuthorityUnavailable("JWKS_EMPTY");
            }
            return keys;
        } catch (AuthorityUnavailable failure) {
            throw failure;
        } catch (RuntimeException failure) {
            throw new AuthorityUnavailable("JWKS_UNAVAILABLE", failure);
        }
    }

    private static SigningKeyView toKey(Map<?, ?> jwk) {
        try {
            Object kid = jwk.get("kid");
            Object n = jwk.get("n");
            Object e = jwk.get("e");
            if (!(kid instanceof String) || !(n instanceof String) || !(e instanceof String)) {
                throw new AuthorityUnavailable("JWKS_INVALID");
            }
            BigInteger modulus = new BigInteger(1, Base64.getUrlDecoder().decode((String) n));
            BigInteger exponent = new BigInteger(1, Base64.getUrlDecoder().decode((String) e));
            PublicKey key = KeyFactory.getInstance("RSA").generatePublic(new RSAPublicKeySpec(modulus, exponent));
            return new SigningKeyView((String) kid, key, "ACTIVE", null);
        } catch (AuthorityUnavailable failure) {
            throw failure;
        } catch (Exception failure) {
            throw new AuthorityUnavailable("JWKS_INVALID", failure);
        }
    }

    @Override
    public boolean tokenRevoked(String poolId, String jti) {
        if (!this.poolId.equals(poolId)) {
            // 非本池令牌不在此权威源覆盖范围：网关按不可核验失败关闭
            throw new AuthorityUnavailable("POOL_NOT_COVERED");
        }
        try {
            return "REVOKED".equals(tokens.tokenStatus(jti));
        } catch (RuntimeException failure) {
            throw new AuthorityUnavailable("TOKEN_STATUS_UNAVAILABLE", failure);
        }
    }

    @Override
    public SessionView session(String poolId, String subject) {
        if (!this.poolId.equals(poolId)) {
            return null;
        }
        try {
            Refresh.SessionView view = refresh.session(poolId, subject);
            return view == null ? null : new SessionView(view.version(), view.revoked(), view.expiresAt());
        } catch (RuntimeException failure) {
            throw new AuthorityUnavailable("SESSION_UNAVAILABLE", failure);
        }
    }

    @Override
    public List<MemberView> members(String poolId, String subject) {
        return members(poolId, subject, Instant.now());
    }

    @Override
    public List<MemberView> members(String poolId, String subject, Instant now) {
        if (!this.poolId.equals(poolId)) {
            return List.of();
        }
        try {
            List<MemberView> loaded = directory.members(poolId, subject, now);
            return loaded == null ? List.of() : loaded;
        } catch (AuthorityUnavailable failure) {
            throw failure;
        } catch (RuntimeException failure) {
            throw new AuthorityUnavailable("DIRECTORY_UNAVAILABLE", failure);
        }
    }

    @Override
    public EntryView entry(String entryId) {
        try {
            return entries.entry(entryId);
        } catch (AuthorityUnavailable failure) {
            throw failure;
        } catch (RuntimeException failure) {
            throw new AuthorityUnavailable("ENTRY_UNAVAILABLE", failure);
        }
    }

    static byte[] utf8(String value) {
        return value.getBytes(StandardCharsets.UTF_8);
    }
}
