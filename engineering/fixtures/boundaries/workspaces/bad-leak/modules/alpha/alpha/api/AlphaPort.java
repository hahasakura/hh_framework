package alpha.api;

import alpha.internal.AlphaEntity;

/** F12 夹具：公开端口签名直接暴露内部实体，属于泄露内部实现。 */
public interface AlphaPort {
    AlphaEntity load(String id);
}
