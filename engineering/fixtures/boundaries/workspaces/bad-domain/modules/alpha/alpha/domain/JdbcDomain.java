package alpha.domain;

import java.sql.Connection;

/** F12 反例：领域对象直接依赖 JDBC 连接。 */
public class JdbcDomain {
    public void touch(Connection connection) {
        // 夹具仅用于边界扫描，不执行真实数据库访问
    }
}
