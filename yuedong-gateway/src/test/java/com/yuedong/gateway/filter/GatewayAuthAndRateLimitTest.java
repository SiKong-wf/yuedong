package com.yuedong.gateway.filter;

import com.yuedong.common.util.JwtUtils;
import com.yuedong.gateway.config.JwtProperties;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.ReactiveValueOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class GatewayAuthAndRateLimitTest {

    private static final String SECRET = "yuedong-local-dev-secret-key-change-in-production-2026";

    @Mock
    private ReactiveStringRedisTemplate redisTemplate;
    @Mock
    private ReactiveValueOperations<String, String> valueOperations;
    @Mock
    private GatewayFilterChain chain;

    private JwtAuthFilter jwtAuthFilter;
    private RateLimitFilter rateLimitFilter;

    @BeforeEach
    void setUp() {
        JwtProperties props = new JwtProperties();
        props.setSecret(SECRET);
        lenient().when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        lenient().when(chain.filter(any())).thenReturn(Mono.empty());
        jwtAuthFilter = new JwtAuthFilter(props, redisTemplate);
        rateLimitFilter = new RateLimitFilter(redisTemplate);
    }

    @Test
    void publicPathWithoutTokenShouldStripSpoofedIdentityHeaders() {
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.get("/api/seckill/list")
                        .header("X-User-Id", "999")
                        .header("X-User-Role", "ADMIN")
                        .build());

        jwtAuthFilter.filter(exchange, chain).block();

        ArgumentCaptor<ServerWebExchange> captor = ArgumentCaptor.forClass(ServerWebExchange.class);
        verify(chain).filter(captor.capture());
        assertNull(captor.getValue().getRequest().getHeaders().getFirst("X-User-Id"));
        assertNull(captor.getValue().getRequest().getHeaders().getFirst("X-User-Role"));
    }

    @Test
    void publicPathWithExpiredTokenShouldFallbackToAnonymousInsteadOf401() {
        String expiredToken = JwtUtils.createToken(SECRET, -5, 1001L, "runner", "USER");
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.get("/api/boards/current")
                        .header("Authorization", "Bearer " + expiredToken)
                        .header("X-User-Id", "1001")
                        .build());

        jwtAuthFilter.filter(exchange, chain).block();

        ArgumentCaptor<ServerWebExchange> captor = ArgumentCaptor.forClass(ServerWebExchange.class);
        verify(chain).filter(captor.capture());
        assertNull(captor.getValue().getRequest().getHeaders().getFirst("X-User-Id"));
    }

    @Test
    void revokedUserTokenShouldBeRejectedWith401OnProtectedPath() {
        String token = JwtUtils.createToken(SECRET, 60, 1002L, "banned", "USER");
        when(valueOperations.get(JwtUtils.INVALID_AFTER_KEY_PREFIX + "1002"))
                .thenReturn(Mono.just(String.valueOf(Long.MAX_VALUE)));

        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.get("/api/orders/page")
                        .header("Authorization", "Bearer " + token)
                        .build());

        jwtAuthFilter.filter(exchange, chain).block();

        assertEquals(HttpStatus.UNAUTHORIZED, exchange.getResponse().getStatusCode());
        verify(chain, never()).filter(any());
    }

    @Test
    @SuppressWarnings("unchecked")
    void rateLimitShouldUseXForwardedForFirstIpAndAtomicLuaScript() {
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.post("/api/auth/login")
                        .header("X-Forwarded-For", "203.0.113.8, 10.0.0.2")
                        .build());
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:login:203.0.113.8")), eq(List.of("60"))))
                .thenReturn(Flux.just(6L));

        rateLimitFilter.filter(exchange, chain).block();

        assertEquals(HttpStatus.TOO_MANY_REQUESTS, exchange.getResponse().getStatusCode());
        verify(chain, never()).filter(any());
    }
}
