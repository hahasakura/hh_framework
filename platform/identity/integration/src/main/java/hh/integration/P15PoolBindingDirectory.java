package hh.integration;

import hh.hhauthbffstarter.application.BffStarter;
import hh.pools.application.BindingService;
import java.util.Map;

/**
 * P02 BFF 的 P15 生产绑定适配器（R13）：仅通过 {@link BindingService#clientPoolAllowed(String, String, String, String)}
 * 公开只读方法判断池/客户端绑定是否有效；不读取、不复制 P15 内部绑定表或绑定记录。
 * 客户端到应用/环境的映射来自受信任服务端配置，浏览器请求不能自报应用或池归属。
 */
public final class P15PoolBindingDirectory implements BffStarter.PoolBindingDirectory {

    /** 受信任服务端配置的客户端归属映射。 */
    public record ClientBinding(String appId, String env) {
    }

    private final BindingService bindings;
    private final Map<String, ClientBinding> clients;

    public P15PoolBindingDirectory(BindingService bindings, Map<String, ClientBinding> clients) {
        if (bindings == null || clients == null) {
            throw new IllegalArgumentException("bindings and clients required");
        }
        this.bindings = bindings;
        this.clients = Map.copyOf(clients);
    }

    @Override
    public boolean clientPoolBound(String poolId, String clientId) {
        ClientBinding client = clientId == null ? null : clients.get(clientId);
        if (client == null) {
            return false;
        }
        return bindings.clientPoolAllowed(client.appId(), client.env(), clientId, poolId);
    }
}
