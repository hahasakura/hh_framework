package beta.app;

import alpha.api.AlphaPort;

/** F12 夹具：beta 只依赖 alpha 公开端口，不接触 alpha 内部包。 */
public final class BetaApp {
    private final AlphaPort alpha;

    public BetaApp(AlphaPort alpha) {
        this.alpha = alpha;
    }

    public String run(String id) {
        return "beta(" + alpha.describe(id) + ")";
    }
}
