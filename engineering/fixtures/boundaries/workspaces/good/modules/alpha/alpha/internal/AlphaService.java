package alpha.internal;

import alpha.api.AlphaPort;

/** F12 夹具：内部实现仅在模块内使用，经 AlphaFacade 以公开端口形态对外提供。 */
public final class AlphaService implements AlphaPort {
    @Override
    public String describe(String id) {
        return "alpha:" + new AlphaEntity(id).label();
    }
}
