package alpha.adapter.remote;

import alpha.api.AlphaPort;
import alpha.internal.AlphaEntity;

/** F12 夹具：远程适配器额外公开方法暴露内部实体，应被拦截。 */
public final class RemoteAlphaAdapter implements AlphaPort {
    @Override
    public String describe(String id) {
        return "remote:" + id;
    }

    /** 违规方法：公开签名返回内部类型。 */
    public AlphaEntity rawEntity() {
        return new AlphaEntity();
    }
}
