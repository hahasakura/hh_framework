package alpha.internal;

import beta.api.BetaPort;

/** F12 夹具：alpha 反向依赖 beta 公开端口，与 beta 形成循环。 */
public final class AlphaCycle {
    public String call(BetaPort port, String id) {
        return "alpha:" + (port == null ? id : id);
    }
}
