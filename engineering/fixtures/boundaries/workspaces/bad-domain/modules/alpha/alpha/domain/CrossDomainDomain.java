package alpha.domain;

import beta.internal.BetaRepo;

/** F12 反例：领域对象直接引用另一上下文的内部仓储。 */
public class CrossDomainDomain {
    public String read(BetaRepo repo) {
        return repo.find();
    }
}
