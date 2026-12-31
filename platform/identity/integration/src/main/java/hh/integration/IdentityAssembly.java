package hh.integration;

import hh.refresh.application.Refresh;
import hh.tokens.application.AccessTokenPort;
import hh.tokens.application.Tokens;

/**
 * 生产装配入口：显式把 H07 公开访问令牌端口 {@link AccessTokenPort} 注入 H09 刷新域，
 * 刷新后的访问令牌只能经 H07 正式签发与验证，不复制签名逻辑、不直连 oauth_token 表。
 */
public final class IdentityAssembly {
    private IdentityAssembly() {
    }

    /** 用 H07 正式签发端口装配 H09 刷新服务（生产唯一装配路径；测试替身不得替换生产装配）。 */
    public static Refresh wireRefresh(Tokens tokens, String refreshJdbcUrl, String user, String password,
                                      String refreshSchema, Refresh.ClientRegistryPort clients, Refresh.Config config) {
        if (tokens == null) {
            throw new IllegalArgumentException("tokens required");
        }
        if (!(tokens instanceof AccessTokenPort port)) {
            throw new IllegalArgumentException("tokens must implement AccessTokenPort");
        }
        return Refresh.of(refreshJdbcUrl, user, password, refreshSchema, clients, port, config);
    }
}
