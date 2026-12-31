package alpha.api;

import alpha.internal.AlphaService;

/** F12 夹具：公开装配入口，仅在方法体内组装内部实现，签名不暴露内部类型。 */
public final class AlphaFacade {
    private AlphaFacade() {}

    /** 通过公开端口返回实现。 */
    public static AlphaPort create() {
        return new AlphaService();
    }
}
