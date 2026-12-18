package com.yuedong.gateway.util;

import org.junit.jupiter.api.Test;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;

import java.net.InetSocketAddress;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ClientIpResolverTest {

    @Test
    void ignoresSpoofedXForwardedForWhenDirectConnectionIsNotTrustedProxy() {
        MockServerHttpRequest request = MockServerHttpRequest.get("/api/products/1")
                .remoteAddress(new InetSocketAddress("198.51.100.25", 54321))
                .header("X-Forwarded-For", "1.2.3.4")
                .header("X-Real-IP", "5.6.7.8")
                .build();

        // 未配置可信代理时直接返回 TCP 对端 IP，杜绝伪造头绕过限流
        assertEquals("198.51.100.25", ClientIpResolver.resolve(request, List.of()));
        assertEquals("198.51.100.25", ClientIpResolver.resolve(request, List.of("10.0.0.0/8", "127.0.0.1")));
    }

    @Test
    void resolvesRightmostUntrustedIpWhenComingFromTrustedProxy() {
        MockServerHttpRequest request = MockServerHttpRequest.get("/api/products/1")
                .remoteAddress(new InetSocketAddress("10.0.1.5", 44321))
                // 攻击者在最左侧伪造了 9.9.9.9，Nginx 将真实客户端 203.0.113.8 追加到右侧，随后又经过一层内网代理 172.16.0.9
                .header("X-Forwarded-For", "9.9.9.9, 203.0.113.8, 172.16.0.9")
                .build();

        String resolved = ClientIpResolver.resolve(request, List.of("10.0.0.0/8", "172.16.0.0/12"));
        assertEquals("203.0.113.8", resolved);
    }

    @Test
    void fallsBackToXRealIpWhenTrustedProxyOmitsXForwardedFor() {
        MockServerHttpRequest request = MockServerHttpRequest.get("/api/auth/login")
                .remoteAddress(new InetSocketAddress("127.0.0.1", 8080))
                .header("X-Real-IP", "203.0.113.9")
                .build();

        assertEquals("203.0.113.9", ClientIpResolver.resolve(request, List.of("127.0.0.1")));
    }

    @Test
    void matchesCidrAndExactIpRulesAccurately() {
        List<String> rules = List.of("10.0.0.0/8", "192.168.10.0/24", "127.0.0.1");
        assertTrue(ClientIpResolver.matchesAny("10.24.0.1", rules));
        assertTrue(ClientIpResolver.matchesAny("192.168.10.42", rules));
        assertTrue(ClientIpResolver.matchesAny("127.0.0.1", rules));
        assertFalse(ClientIpResolver.matchesAny("192.168.11.1", rules));
        assertFalse(ClientIpResolver.matchesAny("203.0.113.1", rules));
    }
}
