package beta.app;

import alpha.internal.AlphaEntity;

/** F12 夹具：越界导入 alpha 内部实体。 */
public final class BetaLeak {
    private AlphaEntity entity;

    public String leak() {
        return entity == null ? "none" : entity.id();
    }
}
