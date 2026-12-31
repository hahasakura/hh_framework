package beta.app;

import alpha.internal.AlphaEntity;

/** F12 夹具：绕过 alpha 公开端口直接引用其内部实体。 */
public final class BetaLeak {
    private final AlphaEntity entity = new AlphaEntity();

    public String leak() {
        return entity.id();
    }
}
