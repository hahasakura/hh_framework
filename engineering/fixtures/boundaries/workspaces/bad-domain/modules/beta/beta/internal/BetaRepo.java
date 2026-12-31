package beta.internal;

/** F12 夹具：beta 上下文的内部仓储，不得被 alpha 领域层引用。 */
public class BetaRepo {
    public String find() {
        return "beta";
    }
}
