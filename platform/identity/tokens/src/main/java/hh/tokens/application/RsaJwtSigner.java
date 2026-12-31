package hh.tokens.application;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.PrivateKey;
import java.security.PublicKey;
import java.security.Signature;
import java.security.interfaces.RSAPublicKey;
import java.util.Arrays;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * H07 参考签名适配器：按池持有 RSA 密钥，签发 RS256 JWT（id_token+jwt / at+jwt）并提供公钥 JWK。
 * 生产环境由 H04 签发密钥服务提供等价能力，本类用于本地真实密码学校验与独立客户端验签。
 */
public final class RsaJwtSigner implements Tokens.SignerPort {
    /** 单池密钥材料：issuer、资源受众、kid 与 RSA 密钥对。 */
    public record PoolKey(String poolId, String issuer, String resourceAudience, String kid, KeyPair keyPair) {
    }

    private final Map<String, PoolKey> byPool = new LinkedHashMap<>();
    private final Map<String, PoolKey> byIssuer = new LinkedHashMap<>();

    public RsaJwtSigner(List<PoolKey> keys) {
        for (PoolKey key : keys) {
            byPool.put(key.poolId(), key);
            byIssuer.put(key.issuer(), key);
        }
    }

    /** 生成 2048 位 RSA 密钥并构造池密钥材料。 */
    public static PoolKey generate(String poolId, String issuer, String resourceAudience, String kid) {
        try {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
            generator.initialize(2048);
            return new PoolKey(poolId, issuer, resourceAudience, kid, generator.generateKeyPair());
        } catch (Exception error) {
            throw new IllegalStateException("rsa key generation failed", error);
        }
    }

    @Override
    public String sign(String poolId, String tokenUse, Map<String, Object> claims) {
        PoolKey key = byPool.get(poolId);
        if (key == null) {
            throw new IllegalArgumentException("unknown pool");
        }
        Map<String, Object> header = new LinkedHashMap<>();
        header.put("alg", "RS256");
        header.put("typ", "id".equals(tokenUse) ? "id_token+jwt" : "at+jwt");
        header.put("kid", key.kid());
        String signingInput = b64(Json.encode(header).getBytes(StandardCharsets.UTF_8)) + "."
                + b64(Json.encode(claims).getBytes(StandardCharsets.UTF_8));
        try {
            Signature signer = Signature.getInstance("SHA256withRSA");
            signer.initSign(key.keyPair().getPrivate());
            signer.update(signingInput.getBytes(StandardCharsets.US_ASCII));
            return signingInput + "." + b64(signer.sign());
        } catch (Exception error) {
            throw new IllegalStateException("sign failed");
        }
    }

    @Override
    public Tokens.VerifiedJwt verify(String jwt) {
        if (jwt == null || jwt.isBlank()) {
            return Tokens.VerifiedJwt.invalid("MALFORMED");
        }
        String[] parts = jwt.split("\\.");
        if (parts.length != 3) {
            return Tokens.VerifiedJwt.invalid("MALFORMED");
        }
        try {
            Map<String, Object> header = Json.parseObject(new String(Base64.getUrlDecoder().decode(parts[0]), StandardCharsets.UTF_8));
            Map<String, Object> claims = Json.parseObject(new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8));
            Object issuer = claims.get("iss");
            PoolKey key = issuer instanceof String text ? byIssuer.get(text) : null;
            if (key == null) {
                return Tokens.VerifiedJwt.invalid("UNKNOWN_ISSUER");
            }
            if (!"RS256".equals(header.get("alg")) || !key.kid().equals(header.get("kid"))) {
                return Tokens.VerifiedJwt.invalid("HEADER_MISMATCH");
            }
            Signature verifier = Signature.getInstance("SHA256withRSA");
            verifier.initVerify(key.keyPair().getPublic());
            verifier.update((parts[0] + "." + parts[1]).getBytes(StandardCharsets.US_ASCII));
            if (!verifier.verify(Base64.getUrlDecoder().decode(parts[2]))) {
                return Tokens.VerifiedJwt.invalid("SIGNATURE_INVALID");
            }
            return new Tokens.VerifiedJwt(true, key.poolId(), null, header, claims);
        } catch (Exception error) {
            return Tokens.VerifiedJwt.invalid("MALFORMED");
        }
    }

    @Override
    public boolean knowsPool(String poolId) {
        return byPool.containsKey(poolId);
    }

    @Override
    public String issuer(String poolId) {
        return require(poolId).issuer();
    }

    @Override
    public String resourceAudience(String poolId) {
        return require(poolId).resourceAudience();
    }

    @Override
    public String kid(String poolId) {
        return require(poolId).kid();
    }

    @Override
    public String alg(String poolId) {
        return "RS256";
    }

    @Override
    public Map<String, Object> publicJwk(String poolId) {
        RSAPublicKey publicKey = (RSAPublicKey) require(poolId).keyPair().getPublic();
        Map<String, Object> jwk = new LinkedHashMap<>();
        jwk.put("kty", "RSA");
        jwk.put("use", "sig");
        jwk.put("alg", "RS256");
        jwk.put("kid", require(poolId).kid());
        jwk.put("n", b64(unsigned(publicKey.getModulus())));
        jwk.put("e", b64(unsigned(publicKey.getPublicExponent())));
        return jwk;
    }

    /** 供独立客户端验签使用的公钥（测试与联调读取 JWKS 后重建）。 */
    public PublicKey publicKey(String poolId) {
        return require(poolId).keyPair().getPublic();
    }

    private PoolKey require(String poolId) {
        PoolKey key = byPool.get(poolId);
        if (key == null) {
            throw new IllegalArgumentException("unknown pool");
        }
        return key;
    }

    private static byte[] unsigned(BigInteger value) {
        byte[] bytes = value.toByteArray();
        return bytes.length > 1 && bytes[0] == 0 ? Arrays.copyOfRange(bytes, 1, bytes.length) : bytes;
    }

    private static String b64(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }
}
