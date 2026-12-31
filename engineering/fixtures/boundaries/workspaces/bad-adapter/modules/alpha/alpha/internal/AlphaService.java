package alpha.internal;

import alpha.api.AlphaPort;

/** F12 夹具：本地实现，公开方法签名只使用 API 类型。 */
public final class AlphaService implements AlphaPort {
    @Override
    public String describe(String id) {
        return "alpha:" + id;
    }
}
