package boot;

import alpha.api.AlphaFacade;
import beta.app.BetaApp;

/** F12 夹具：唯一启动入口，通过公开端口完成跨模块调用。 */
public final class Main {
    private Main() {}

    public static void main(String[] args) {
        System.out.println("OK " + new BetaApp(AlphaFacade.create()).run("order-1"));
    }
}
