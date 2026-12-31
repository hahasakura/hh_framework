package alpha.domain;

import hh.database.api.DatabasePorts.PostgresDialect;

/** F12 反例：领域对象直接依赖 JDBC 方言实现，应被边界门禁拦截。 */
public class DialectDomain {
    public String dialect() {
        return new PostgresDialect().toString();
    }
}
