package com.yuedong.gateway.filter;

import com.yuedong.gateway.config.RateLimitProperties;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.ReactiveValueOperations;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import reactor.core.publisher.Mono;

import java.time.Duration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class SeckillRateLimitFilterTest {

    @Mock
    private ReactiveStringRedisTemplate redisTemplate;
    @Mock
    private ReactiveValueOperations<String, String> valueOperations;
    @Mock
    private GatewayFilterChain chain;

    private SeckillRateLimitFilter filter;

    @BeforeEach
    void setUp() {
        lenient().when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        lenient().when(chain.filter(any())).thenReturn(Mono.empty());
        filter = new SeckillRateLimitFilter(redisTemplate, new RateLimitProperties());
    }

    @Test
    void allowsFirstSeckillRequestAndBlocksRepeatedRequestWithinCooldown() {
        MockServerWebExchange first = MockServerWebExchange.from(
                MockServerHttpRequest.post("/api/seckill/9001/order")
                        .header("X-User-Id", "1001")
                        .build());
        when(valueOperations.setIfAbsent("yuedong:rate:seckill:1001:9001", "1", Duration.ofSeconds(2)))
                .thenReturn(Mono.just(true));

        filter.filter(first, chain).block();
        verify(chain).filter(first);

        MockServerWebExchange second = MockServerWebExchange.from(
                MockServerHttpRequest.post("/api/seckill/9001/order")
                        .header("X-User-Id", "1001")
                        .build());
        when(valueOperations.setIfAbsent("yuedong:rate:seckill:1001:9001", "1", Duration.ofSeconds(2)))
                .thenReturn(Mono.just(false));

        filter.filter(second, chain).block();
        assertEquals(HttpStatus.TOO_MANY_REQUESTS, second.getResponse().getStatusCode());
        assertEquals("2", second.getResponse().getHeaders().getFirst("Retry-After"));
        verify(chain, never()).filter(second);
    }

    @Test
    void allowsFirstCouponReceiveAndBlocksRepeatedRequestWithinCooldown() {
        MockServerWebExchange first = MockServerWebExchange.from(
                MockServerHttpRequest.post("/api/user-coupons/5001/receive")
                        .header("X-User-Id", "1001")
                        .build());
        when(valueOperations.setIfAbsent("yuedong:rate:coupon:1001:5001", "1", Duration.ofSeconds(2)))
                .thenReturn(Mono.just(true));

        filter.filter(first, chain).block();
        verify(chain).filter(first);

        MockServerWebExchange second = MockServerWebExchange.from(
                MockServerHttpRequest.post("/api/user-coupons/5001/receive")
                        .header("X-User-Id", "1001")
                        .build());
        when(valueOperations.setIfAbsent("yuedong:rate:coupon:1001:5001", "1", Duration.ofSeconds(2)))
                .thenReturn(Mono.just(false));

        filter.filter(second, chain).block();
        assertEquals(HttpStatus.TOO_MANY_REQUESTS, second.getResponse().getStatusCode());
        assertEquals("2", second.getResponse().getHeaders().getFirst("Retry-After"));
        verify(chain, never()).filter(second);
    }

    @Test
    void ignoresNonPurchaseWriteRequests() {
        MockServerWebExchange listReq = MockServerWebExchange.from(
                MockServerHttpRequest.get("/api/seckill/list").build());

        filter.filter(listReq, chain).block();
        verify(chain).filter(listReq);
        verify(redisTemplate, never()).opsForValue();
    }
}
