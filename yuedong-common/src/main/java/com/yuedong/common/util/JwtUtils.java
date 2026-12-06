/*
 * 文件说明：JWT 工具类 JwtUtils。
 * 所属层：yuedong-common 工具类。
 * 被调用方：yuedong-user 登录时签发 token；yuedong-gateway 的 JwtAuthFilter 校验 token。
 * 依赖：jjwt（HS256）、配置中的共享 secret。
 */
package com.yuedong.common.util;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.SignatureAlgorithm;
import io.jsonwebtoken.security.Keys;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.util.Date;

/**
 * JWT 签发与解析工具。
 *
 * <p>使用 HS256 对称签名，secret 由配置提供，签发方（yuedong-user）与校验方（yuedong-gateway）必须一致。
 * subject 存放用户 ID，另含 username、role 两个自定义 claim。</p>
 */
public final class JwtUtils {

    private JwtUtils() {
    }

    /**
     * 由字符串 secret 生成 HMAC 密钥；secret 需满足 HS256 的最小长度要求。
     */
    private static SecretKey key(String secret) {
        return Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8));
    }

    /**
     * 签发 token。
     *
     * @param secret        签名密钥
     * @param expireMinutes 有效期（分钟）
     * @param userId        用户 ID，写入 subject
     * @param username      用户名
     * @param role          角色，用于网关的管理员权限判断
     * @return 紧凑格式的 JWT 字符串
     */
    /** Redis 令牌吊销水位线 Key 前缀：存储某用户最早允许通行的签发毫秒时间戳。 */
    public static final String INVALID_AFTER_KEY_PREFIX = "yuedong:auth:invalidAfter:";

    public static String createToken(String secret, long expireMinutes,
                                     Long userId, String username, String role) {
        Date now = new Date();
        Date expire = new Date(now.getTime() + expireMinutes * 60_000);
        return Jwts.builder()
                .setSubject(String.valueOf(userId))
                .claim("username", username)
                .claim("role", role)
                .claim("iatMs", now.getTime())
                .setIssuedAt(now)
                .setExpiration(expire)
                .signWith(key(secret), SignatureAlgorithm.HS256)
                .compact();
    }

    /**
     * 解析并校验 token 的签名与有效期。
     *
     * @return token 中的 claims
     * @throws RuntimeException 签名不合法、格式错误或 token 已过期时由 jjwt 抛出
     */
    public static Claims parseToken(String secret, String token) {
        return Jwts.parserBuilder()
                .setSigningKey(key(secret))
                .build()
                .parseClaimsJws(token)
                .getBody();
    }
}
