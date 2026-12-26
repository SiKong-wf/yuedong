package com.yuedong.gateway.filter;

import com.yuedong.common.util.JwtUtils;
import com.yuedong.gateway.config.JwtProperties;
import com.yuedong.gateway.config.RateLimitProperties;
import com.yuedong.gateway.util.TokenBucketLimiter;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.ReactiveValueOperations;
import org.springframework.data.redis.core.ReactiveZSetOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.net.InetSocketAddress;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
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
    private ReactiveZSetOperations<String, String> zSetOperations;
    @Mock
    private GatewayFilterChain chain;

    private RateLimitProperties properties;
    private TokenBucketLimiter limiter;
    private EdgeRateLimitFilter edgeRateLimitFilter;
    private JwtAuthFilter jwtAuthFilter;
    private RateLimitFilter rateLimitFilter;
    private SeckillRateLimitFilter seckillRateLimitFilter;

    @BeforeEach
    void setUp() {
        JwtProperties jwtProps = new JwtProperties();
        jwtProps.setSecret(SECRET);
        properties = new RateLimitProperties();
        lenient().when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        lenient().when(redisTemplate.opsForZSet()).thenReturn(zSetOperations);
        lenient().when(zSetOperations.remove(any(), any())).thenReturn(Mono.just(1L));
        lenient().when(chain.filter(any())).thenReturn(Mono.empty());

        limiter = new TokenBucketLimiter(redisTemplate);
        edgeRateLimitFilter = new EdgeRateLimitFilter(limiter, properties);
        jwtAuthFilter = new JwtAuthFilter(jwtProps, redisTemplate);
        rateLimitFilter = new RateLimitFilter(limiter, properties);
        seckillRateLimitFilter = new SeckillRateLimitFilter(redisTemplate, properties);
    }

    @Test
    void filterOrderShouldBeEdgeThenJwtThenIdentityRateLimitThenPurchaseCooldown() {
        assertTrue(edgeRateLimitFilter.getOrder() < jwtAuthFilter.getOrder());
        assertTrue(jwtAuthFilter.getOrder() < rateLimitFilter.getOrder());
        assertTrue(rateLimitFilter.getOrder() < seckillRateLimitFilter.getOrder());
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
    void authenticatedRequestShouldRateLimitByUserIdInsteadOfSharedNatIp() {
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.post("/api/orders")
                        .remoteAddress(new InetSocketAddress("203.0.113.10", 12345))
                        .header("X-User-Id", "10086")
                        .build());
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:api:user:10086")), anyList()))
                .thenReturn(Flux.just(List.of(1L, 29L, 0L)));

        rateLimitFilter.filter(exchange, chain).block();

        verify(chain).filter(exchange);
        assertEquals("30", exchange.getResponse().getHeaders().getFirst("X-RateLimit-Limit"));
        assertEquals("29", exchange.getResponse().getHeaders().getFirst("X-RateLimit-Remaining"));
    }

    @Test
    @SuppressWarnings("unchecked")
    void rateLimitRejectedShouldReturn429WithRetryAfterAndRateLimitHeaders() {
        properties.setTrustedProxies(List.of("10.0.0.0/8"));
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.post("/api/auth/register")
                        .remoteAddress(new InetSocketAddress("10.0.0.2", 50000))
                        .header("X-Forwarded-For", "9.9.9.9, 203.0.113.8")
                        .build());
        // 从右向左跳过可信代理，提取真实 IP 203.0.113.8
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:register:ip:203.0.113.8")), anyList()))
                .thenReturn(Flux.just(List.of(0L, 0L, 3500L)));

        rateLimitFilter.filter(exchange, chain).block();

        assertEquals(HttpStatus.TOO_MANY_REQUESTS, exchange.getResponse().getStatusCode());
        assertEquals("4", exchange.getResponse().getHeaders().getFirst("Retry-After"));
        assertEquals("5", exchange.getResponse().getHeaders().getFirst("X-RateLimit-Limit"));
        assertEquals("0", exchange.getResponse().getHeaders().getFirst("X-RateLimit-Remaining"));
        assertNotNull(exchange.getResponse().getHeaders().getFirst("X-RateLimit-Reset"));
        verify(chain, never()).filter(any());
    }

    @Test
    @SuppressWarnings("unchecked")
    void aiChatShouldEnforceBothTokenBucketAndConcurrencyAndReleaseSlotAfterComplete() {
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.post("/agent/chat/stream")
                        .header("X-User-Id", "2001")
                        .build());
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:ai:user:2001")), anyList()))
                .thenReturn(Flux.just(List.of(1L, 4L, 0L)));
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:ai:conc:user:2001")), anyList()))
                .thenReturn(Flux.just(1L));

        rateLimitFilter.filter(exchange, chain).block();

        verify(chain).filter(exchange);
        verify(zSetOperations).remove(eq("yuedong:rate:ai:conc:user:2001"), any());
    }

    @Test
    @SuppressWarnings("unchecked")
    void aiChatExceedingConcurrencyLimitShouldReturn429() {
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.post("/agent/chat/stream")
                        .header("X-User-Id", "2002")
                        .build());
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:ai:user:2002")), anyList()))
                .thenReturn(Flux.just(List.of(1L, 4L, 0L)));
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:ai:conc:user:2002")), anyList()))
                .thenReturn(Flux.just(0L));

        rateLimitFilter.filter(exchange, chain).block();

        assertEquals(HttpStatus.TOO_MANY_REQUESTS, exchange.getResponse().getStatusCode());
        assertEquals("3", exchange.getResponse().getHeaders().getFirst("Retry-After"));
        verify(chain, never()).filter(any());
    }

    @Test
    @SuppressWarnings("unchecked")
    void pollingEndpointsShouldUseDedicatedPollBucket() {
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.get("/api/seckill/orders/9001/result")
                        .header("X-User-Id", "3001")
                        .build());
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:poll:user:3001")), anyList()))
                .thenReturn(Flux.just(List.of(1L, 39L, 0L)));

        rateLimitFilter.filter(exchange, chain).block();

        verify(chain).filter(exchange);
        assertEquals("40", exchange.getResponse().getHeaders().getFirst("X-RateLimit-Limit"));
    }

    @Test
    void edgeFilterShouldSkipOptionsAndInternalBypassIps() {
        properties.setEdgeBypassIps(List.of("10.10.0.0/16"));
        MockServerWebExchange optionsReq = MockServerWebExchange.from(
                MockServerHttpRequest.options("/api/orders").build());
        MockServerWebExchange agentCallbackReq = MockServerWebExchange.from(
                MockServerHttpRequest.get("/api/sport/records")
                        .remoteAddress(new InetSocketAddress("10.10.1.8", 41234))
                        .build());

        edgeRateLimitFilter.filter(optionsReq, chain).block();
        edgeRateLimitFilter.filter(agentCallbackReq, chain).block();

        verify(chain).filter(optionsReq);
        verify(chain).filter(agentCallbackReq);
        verify(redisTemplate, never()).execute(any(RedisScript.class), anyList(), anyList());
    }

    @Test
    @SuppressWarnings("unchecked")
    void edgeFilterShouldBypassLayer1AndStripHeaderWhenInternalTokenAndBearerMatch() {
        properties.setInternalSourceToken("agent-secret-2026");
        MockServerWebExchange exchange = MockServerWebExchange.from(
                MockServerHttpRequest.get("/api/sport/records")
                        .remoteAddress(new InetSocketAddress("203.0.113.20", 41234))
                        .header("Authorization", "Bearer user-jwt-token")
                        .header(EdgeRateLimitFilter.INTERNAL_SOURCE_HEADER, "agent-secret-2026")
                        .build());

        edgeRateLimitFilter.filter(exchange, chain).block();

        ArgumentCaptor<ServerWebExchange> captor = ArgumentCaptor.forClass(ServerWebExchange.class);
        verify(chain).filter(captor.capture());
        assertNull(captor.getValue().getRequest().getHeaders().getFirst(EdgeRateLimitFilter.INTERNAL_SOURCE_HEADER));
        verify(redisTemplate, never()).execute(any(RedisScript.class), anyList(), anyList());
    }

    @Test
    @SuppressWarnings("unchecked")
    void edgeFilterShouldEnforceLayer1AndStripHeaderWhenInternalTokenLacksBearerOrMismatch() {
        properties.setInternalSourceToken("agent-secret-2026");
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of("yuedong:rate:edge:ip:203.0.113.21")), anyList()))
                .thenReturn(Flux.just(List.of(1L, 199L, 0L)));

        // 1. 有正确令牌但无 Bearer 鉴权头（如登录接口）：不得跳过 Layer 1，且仍剥离该头
        MockServerWebExchange noBearerReq = MockServerWebExchange.from(
                MockServerHttpRequest.post("/api/auth/login")
                        .remoteAddress(new InetSocketAddress("203.0.113.21", 41235))
                        .header(EdgeRateLimitFilter.INTERNAL_SOURCE_HEADER, "agent-secret-2026")
                        .build());
        edgeRateLimitFilter.filter(noBearerReq, chain).block();

        // 2. 有 Bearer 但令牌不匹配：不得跳过 Layer 1，且仍剥离该头
        MockServerWebExchange wrongTokenReq = MockServerWebExchange.from(
                MockServerHttpRequest.get("/api/sport/records")
                        .remoteAddress(new InetSocketAddress("203.0.113.21", 41236))
                        .header("Authorization", "Bearer user-jwt-token")
                        .header(EdgeRateLimitFilter.INTERNAL_SOURCE_HEADER, "wrong-secret")
                        .build());
        edgeRateLimitFilter.filter(wrongTokenReq, chain).block();

        ArgumentCaptor<ServerWebExchange> captor = ArgumentCaptor.forClass(ServerWebExchange.class);
        verify(chain, org.mockito.Mockito.times(2)).filter(captor.capture());
        for (ServerWebExchange forwarded : captor.getAllValues()) {
            assertNull(forwarded.getRequest().getHeaders().getFirst(EdgeRateLimitFilter.INTERNAL_SOURCE_HEADER));
        }
        verify(redisTemplate, org.mockito.Mockito.times(2))
                .execute(any(RedisScript.class), eq(List.of("yuedong:rate:edge:ip:203.0.113.21")), anyList());
    }
}
