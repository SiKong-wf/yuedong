/*
 * 职责：验证防伪抢购/领券请求令牌签发、长度/字符约束、时间窗宽限边界与防伪造/防跨活动/防跨用户验签。
 * 所属层：test
 * 被谁调用：JUnit 5（mvn test）
 */
package com.yuedong.product.service;

import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class PurchaseRequestTokenServiceTest {

    private static final String SECRET = "test-purchase-token-secret-key-2026-abcdef";

    @Test
    void issuedTokenShouldBeCompactUrlSafeAndWithin64Chars() {
        MutableClock clock = new MutableClock(1_760_000_000_000L);
        PurchaseRequestTokenService service = new PurchaseRequestTokenService(SECRET, 500L, 86_400_000L, clock);

        String token = service.issue(PurchaseLedger.SALE, 1001L, 2002L);

        assertTrue(token.startsWith("pt1."));
        assertTrue(token.length() <= 64, "token 长度必须兼容 64 字符 requestId 上限，实际=" + token.length());
        assertTrue(token.matches("^[A-Za-z0-9._-]+$"), "token 必须仅包含 URL 安全字符且不含冒号");
    }

    @Test
    void shouldAllowWithinSoldOutWindowAndRejectAfterSkewOrExpired() {
        MutableClock clock = new MutableClock(1_760_000_000_000L);
        PurchaseRequestTokenService service = new PurchaseRequestTokenService(SECRET, 500L, 60_000L, clock);

        String beforeSoldOut = service.issue(PurchaseLedger.SALE, 11L, 1001L);
        long soldOutAt = 1_760_000_000_100L;

        // 签发于售罄前 -> 放行
        clock.set(soldOutAt + 200L);
        assertTrue(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, beforeSoldOut, soldOutAt));

        // 签发于售罄后但在多机时钟宽限内（+500ms 边界）-> 放行
        clock.set(soldOutAt + 500L);
        String atSkewBoundary = service.issue(PurchaseLedger.SALE, 11L, 1001L);
        assertTrue(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, atSkewBoundary, soldOutAt));

        // 签发于售罄后且超出时钟宽限（+501ms）-> JVM 内存直接拦截
        clock.set(soldOutAt + 501L);
        String afterSkew = service.issue(PurchaseLedger.SALE, 11L, 1001L);
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, afterSkew, soldOutAt));

        // 超过 maxAgeMs 的陈旧令牌 -> JVM 内存直接拦截
        clock.set(1_760_000_060_001L);
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, beforeSoldOut, soldOutAt));
    }

    @Test
    void shouldRejectUnsignedForgedOrReplayedTokens() {
        MutableClock clock = new MutableClock(1_760_000_000_000L);
        PurchaseRequestTokenService service = new PurchaseRequestTokenService(SECRET, 500L, 86_400_000L, clock);
        PurchaseRequestTokenService otherSecret = new PurchaseRequestTokenService(
                "another-secret-key-2026-999999999999", 500L, 86_400_000L, clock);

        String valid = service.issue(PurchaseLedger.SALE, 11L, 1001L);
        long soldOutAt = 1_760_000_000_100L;

        // 未签名随机 UUID / 普通字符串
        assertFalse(service.allowSoldOutIdempotencyLookup(
                PurchaseLedger.SALE, 11L, 1001L, "550e8400-e29b-41d4-a716-446655440000", soldOutAt));
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, "retry-1", soldOutAt));

        // 篡改时间戳（试图把时间往前改）
        String[] parts = valid.split("\\.");
        String backdatedTs = Long.toString(1_759_999_990_000L, 36);
        String forgedTime = parts[0] + "." + backdatedTs + "." + parts[2] + "." + parts[3];
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, forgedTime, soldOutAt));

        // 篡改签名首位与末位（同时验证无 Base64 尾比特延展性漏洞）
        String sig = parts[3];
        char flippedHead = sig.charAt(0) == 'A' ? 'B' : 'A';
        String forgedHead = parts[0] + "." + parts[1] + "." + parts[2] + "." + flippedHead + sig.substring(1);
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, forgedHead, soldOutAt));
        char flippedTail = sig.charAt(sig.length() - 1) == 'A' ? 'B' : 'A';
        String forgedTail = parts[0] + "." + parts[1] + "." + parts[2] + "." + sig.substring(0, sig.length() - 1) + flippedTail;
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, forgedTail, soldOutAt));

        // 跨用户盗用 / 跨活动盗用 / 跨业务类型盗用 / 不同密钥
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1002L, valid, soldOutAt));
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 12L, 1001L, valid, soldOutAt));
        assertFalse(service.allowSoldOutIdempotencyLookup(PurchaseLedger.COUPON, 11L, 1001L, valid, soldOutAt));
        assertFalse(otherSecret.allowSoldOutIdempotencyLookup(PurchaseLedger.SALE, 11L, 1001L, valid, soldOutAt));
    }

    static final class MutableClock extends Clock {
        private final AtomicLong millis;

        MutableClock(long initialMillis) {
            this.millis = new AtomicLong(initialMillis);
        }

        void set(long newMillis) {
            millis.set(newMillis);
        }

        void advance(long deltaMillis) {
            millis.addAndGet(deltaMillis);
        }

        @Override
        public ZoneId getZone() {
            return ZoneId.of("UTC");
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }

        @Override
        public Instant instant() {
            return Instant.ofEpochMilli(millis.get());
        }

        @Override
        public long millis() {
            return millis.get();
        }
    }
}
