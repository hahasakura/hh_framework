package beta.app;

/** F12 反例：beta 直接写入 alpha 拥有的私有表，应被 SQL 归属扫描拦截。 */
public final class BetaWriter {
    public String insertSql() {
        return "INSERT INTO alpha_fact(id, value) VALUES (?, ?)";
    }

    public String ownSql() {
        return "INSERT INTO beta_fact(id, value) VALUES (?, ?)";
    }
}
