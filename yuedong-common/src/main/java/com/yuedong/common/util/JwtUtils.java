/*
 * 文件说明：JWT 工具类 JwtUtils。
 * 所属层：yuedong-common 工具类。
 * 被调用方：yuedong-user 签发与吊销 token；yuedong-gateway 的 JwtAuthFilter 校验 token。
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
 * 基于 HS256 对称签名，签发方（yuedong-user）与校验方（yuedong-gateway）须共享同一 secret；
 * {@code sub} 存用户 ID，自定义 claim 包含 {@code username}、{@code role} 与毫秒级签发时间 {@code iatMs}。
 */
public final class JwtUtils {

    private JwtUtils() {
    }

    /** HS256 要求密钥字节长度不少于 256 bit（32 字节）。 */
    private static SecretKey key(String secret) {
        return Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8));
    }

    /** Redis 令牌吊销水位线 Key 前缀：值为该用户允许通行的最早签发毫秒时间戳。 */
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

    /** 校验签名与有效期并返回 claims；签名错误、格式非法或已过期时由 jjwt 抛出异常。 */
    public static Claims parseToken(String secret, String token) {
        return Jwts.parserBuilder()
                .setSigningKey(key(secret))
                .build()
                .parseClaimsJws(token)
                .getBody();
    }
}
