package hh.boot.identity;

import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.PrivateKey;
import java.security.PublicKey;
import java.security.spec.PKCS8EncodedKeySpec;
import java.security.spec.X509EncodedKeySpec;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.Base64;

/**
 * H04 签发密钥持久化：把身份池的 RSA 密钥对落在 iam_keys.signing_key，
 * 重启与多副本共用同一密钥，避免每次启动重新生成导致已签发令牌全部失效或验签不一致。
 */
public final class IamKeyStore {
    /** 已加载的池密钥：kid 与 RSA 密钥对。 */
    public record LoadedKey(String kid, KeyPair keyPair) {
    }

    private IamKeyStore() {
    }

    public static LoadedKey loadOrCreate(String jdbcUrl, String dbUser, String dbPassword, String poolId, String kid,
                                         String issuer, String resourceAudience) {
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword)) {
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT kid, private_key, public_key FROM iam_keys.signing_key WHERE pool_id = ?")) {
                query.setString(1, poolId);
                try (ResultSet rs = query.executeQuery()) {
                    if (rs.next()) {
                        KeyFactory factory = KeyFactory.getInstance("RSA");
                        PrivateKey privateKey = factory.generatePrivate(
                                new PKCS8EncodedKeySpec(Base64.getDecoder().decode(rs.getString(2))));
                        PublicKey publicKey = factory.generatePublic(
                                new X509EncodedKeySpec(Base64.getDecoder().decode(rs.getString(3))));
                        try (PreparedStatement update = connection.prepareStatement(
                                "UPDATE iam_keys.signing_key SET issuer = ?, resource_audience = ?, updated_at = ? "
                                        + "WHERE pool_id = ?")) {
                            update.setString(1, issuer);
                            update.setString(2, resourceAudience);
                            update.setTimestamp(3, Timestamp.from(Instant.now()));
                            update.setString(4, poolId);
                            update.executeUpdate();
                        }
                        return new LoadedKey(rs.getString(1), new KeyPair(publicKey, privateKey));
                    }
                }
            }
            KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
            generator.initialize(2048);
            KeyPair keyPair = generator.generateKeyPair();
            Timestamp now = Timestamp.from(Instant.now());
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO iam_keys.signing_key (pool_id, kid, issuer, resource_audience, private_key, "
                            + "public_key, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")) {
                insert.setString(1, poolId);
                insert.setString(2, kid);
                insert.setString(3, issuer);
                insert.setString(4, resourceAudience);
                insert.setString(5, Base64.getEncoder().encodeToString(keyPair.getPrivate().getEncoded()));
                insert.setString(6, Base64.getEncoder().encodeToString(keyPair.getPublic().getEncoded()));
                insert.setTimestamp(7, now);
                insert.setTimestamp(8, now);
                insert.executeUpdate();
            }
            return new LoadedKey(kid, keyPair);
        } catch (SQLException failure) {
            throw new IllegalStateException("signing key store unavailable: " + failure.getMessage(), failure);
        } catch (Exception failure) {
            throw new IllegalStateException("signing key load failed: " + failure.getMessage(), failure);
        }
    }
}
