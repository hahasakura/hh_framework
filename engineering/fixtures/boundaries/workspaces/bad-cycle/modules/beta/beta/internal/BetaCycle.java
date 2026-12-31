package beta.internal;

import alpha.api.AlphaPort;

/** F12 夹具：beta 反向依赖 alpha 公开端口，与 alpha 形成循环。 */
public final class BetaCycle {
    public String call(AlphaPort port, String id) {
        return "beta:" + (port == null ? id : id);
    }
}
