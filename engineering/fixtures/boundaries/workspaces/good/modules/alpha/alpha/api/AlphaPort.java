package alpha.api;

/** F12 夹具：alpha 的公开端口，跨模块只能经该接口调用。 */
public interface AlphaPort {
    String describe(String id);
}
