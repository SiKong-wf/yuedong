/*
 * 职责：秒杀与领券请求令牌签发与售罄挡板时间窗验签服务。
 * 所属层：service（安全与防穿透组件）
 * 被谁调用：SeckillService、CouponService
 * 依赖：HMAC-SHA256 共享密钥、配置时钟容差与最大有效期
 */
package com.yuedong.product.service;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Clock;
import java.util.Arrays;
import java.util.Base64;

/**
 * 服务端签发带时间戳的防伪抢购请求令牌（格式：{@code pt1.<tsBase36>.<nonce>.<sig>}，长度 <= 48 字符，兼容 64 字符 requestId 上限）。
 *
 * <p>核心作用：
 * 1. 绑定 {@code kind + targetId + userId + issuedAtMs + nonce} 计算 HMAC-SHA256 签名，杜绝客户端伪造早于售罄时间的时间戳，
 *    也杜绝跨活动、跨用户盗用令牌穿透售罄挡板；
 * 2. 本机售罄挡板命中时，仅放行“验签通过且 {@code issuedAtMs <= soldOutAtMs + clockSkewMs} 且未超过 {@code maxAgeMs}”的令牌
 *    去查 Redis 幂等键 {@code idemKey}，把售罄后新发起的请求、未签名随机 UUID 与过期令牌全部拦截在 JVM 内存（0 Redis、0 DB）。</p>
 */
@Service
public class PurchaseRequestTokenService {

    private static final String VERSION = "pt1";
    private static final String HMAC_ALGORITHM = "HmacSHA256";
    private static final int NONCE_BYTES = 8;
    private static final int SIG_BYTES = 16;
    private static final int MAX_TOKEN_LENGTH = 64;

    public static final long DEFAULT_CLOCK_SKEW_MS = 500L;
    public static final long DEFAULT_MAX_AGE_MS = 86_400_000L;

    private final SecretKeySpec secretKey;
    private final long clockSkewMs;
    private final long maxAgeMs;
    private final Clock clock;
    private final SecureRandom secureRandom = new SecureRandom();
    private final ThreadLocal<Mac> macLocal;

    @Autowired
    public PurchaseRequestTokenService(
            @Value("${yuedong.purchase.token.secret:}") String secret,
            @Value("${yuedong.purchase.token.clock-skew-ms:500}") long clockSkewMs,
            @Value("${yuedong.purchase.token.max-age-ms:86400000}") long maxAgeMs) {
        this(secret, clockSkewMs, maxAgeMs, Clock.systemUTC());
    }

    PurchaseRequestTokenService(String secret, long clockSkewMs, long maxAgeMs, Clock clock) {
        if (!StringUtils.hasText(secret)) {
            throw new IllegalStateException("yuedong.purchase.token.secret 不能为空");
        }
        this.secretKey = new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), HMAC_ALGORITHM);
        this.clockSkewMs = Math.max(0L, clockSkewMs);
        this.maxAgeMs = Math.max(1_000L, maxAgeMs);
        this.clock = clock == null ? Clock.systemUTC() : clock;
        this.macLocal = ThreadLocal.withInitial(this::newMac);
    }

    /**
     * 纯 CPU 签发带当前服务器毫秒时间戳的抢购/领券幂等请求令牌（0 Redis、0 DB）。
     */
    public String issue(String kind, long targetId, long userId) {
        if (!StringUtils.hasText(kind)) {
            throw new IllegalArgumentException("kind 不能为空");
        }
        String ts = Long.toString(clock.millis(), 36);
        byte[] nonceBytes = new byte[NONCE_BYTES];
        secureRandom.nextBytes(nonceBytes);
        String nonce = Base64.getUrlEncoder().withoutPadding().encodeToString(nonceBytes);
        String sig = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(signBytes(kind, targetId, userId, ts, nonce));
        return VERSION + "." + ts + "." + nonce + "." + sig;
    }

    /**
     * 判断售罄挡板命中时，是否允许该 requestId 穿透去查询一次只读 Redis 幂等键 {@code idemKey}。
     * 仅当令牌格式合法、签发时间在 {@code [now - maxAgeMs, soldOutAtMs + clockSkewMs]} 窗口内，
     * 且对 {@code (kind, targetId, userId, ts, nonce)} 的 HMAC-SHA256 校验通过时才返回 true。
     */
    public boolean allowSoldOutIdempotencyLookup(String kind, long targetId, long userId,
                                                 String requestId, long soldOutAtMs) {
        if (!StringUtils.hasText(kind) || !StringUtils.hasText(requestId) || requestId.length() > MAX_TOKEN_LENGTH) {
            return false;
        }
        int p1 = requestId.indexOf('.');
        int p2 = p1 > 0 ? requestId.indexOf('.', p1 + 1) : -1;
        int p3 = p2 > 0 ? requestId.indexOf('.', p2 + 1) : -1;
        if (p1 <= 0 || p2 <= p1 + 1 || p3 <= p2 + 1 || p3 >= requestId.length() - 1
                || requestId.indexOf('.', p3 + 1) >= 0) {
            return false;
        }
        if (!VERSION.equals(requestId.substring(0, p1))) {
            return false;
        }
        String ts = requestId.substring(p1 + 1, p2);
        String nonce = requestId.substring(p2 + 1, p3);
        String sig = requestId.substring(p3 + 1);

        long issuedAtMs;
        try {
            issuedAtMs = Long.parseLong(ts, 36);
        } catch (NumberFormatException e) {
            return false;
        }
        if (issuedAtMs <= 0L) {
            return false;
        }
        // 晚于本机售罄时刻 + 时钟容差才签发的请求，在因果上不可能中单，直接在 JVM 内存拦截
        if (issuedAtMs - soldOutAtMs > clockSkewMs) {
            return false;
        }
        // 超过幂等键最大有效期的陈旧令牌同样直接拦截，防止囤积历史令牌穿透挡板
        if (clock.millis() - issuedAtMs > maxAgeMs) {
            return false;
        }

        String expectedSig = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(signBytes(kind, targetId, userId, ts, nonce));
        return MessageDigest.isEqual(
                expectedSig.getBytes(StandardCharsets.US_ASCII),
                sig.getBytes(StandardCharsets.US_ASCII));
    }

    public long getClockSkewMs() {
        return clockSkewMs;
    }

    private byte[] signBytes(String kind, long targetId, long userId, String ts, String nonce) {
        String payload = VERSION + "|" + kind + "|" + targetId + "|" + userId + "|" + ts + "|" + nonce;
        byte[] digest = macLocal.get().doFinal(payload.getBytes(StandardCharsets.UTF_8));
        return Arrays.copyOf(digest, SIG_BYTES);
    }

    private Mac newMac() {
        try {
            Mac mac = Mac.getInstance(HMAC_ALGORITHM);
            mac.init(secretKey);
            return mac;
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("初始化 HMAC-SHA256 失败", e);
        }
    }
}
