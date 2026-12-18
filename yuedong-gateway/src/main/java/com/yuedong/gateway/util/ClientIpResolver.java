/*
 * 文件说明：可信客户端 IP 解析工具 ClientIpResolver。
 * 所属层：yuedong-gateway 工具类。
 * 被调用方：EdgeRateLimitFilter、RateLimitFilter。
 * 依赖：RateLimitProperties.trustedProxies。
 */
package com.yuedong.gateway.util;

import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.util.StringUtils;

import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.UnknownHostException;
import java.util.ArrayList;
import java.util.List;

/**
 * 可信客户端 IP 解析器。
 *
 * <p>仅当 TCP 直连来源（RemoteAddress）命中受信任代理名单时，才解析反向代理透传的
 * {@code X-Forwarded-For}（从右往左跳过可信代理，防止客户端在左侧伪造假 IP）或 {@code X-Real-IP}；
 * 否则直接返回直连地址，彻底杜绝通过伪造请求头绕过限流。</p>
 */
public final class ClientIpResolver {

    private ClientIpResolver() {
    }

    /**
     * 解析真实客户端 IP。
     */
    public static String resolve(ServerHttpRequest request, List<String> trustedProxies) {
        String remoteIp = extractRemoteIp(request);
        if (!matchesAny(remoteIp, trustedProxies)) {
            return remoteIp;
        }

        String xff = request.getHeaders().getFirst("X-Forwarded-For");
        if (StringUtils.hasText(xff)) {
            String[] parts = xff.split(",");
            List<String> validHops = new ArrayList<>(parts.length);
            for (String raw : parts) {
                String candidate = raw.trim();
                if (StringUtils.hasText(candidate) && !"unknown".equalsIgnoreCase(candidate)) {
                    validHops.add(candidate);
                }
            }
            if (!validHops.isEmpty()) {
                // 从右往左跳过自家受信任代理，第一个非代理 IP 即为真实来源
                for (int i = validHops.size() - 1; i >= 0; i--) {
                    String hop = validHops.get(i);
                    if (!matchesAny(hop, trustedProxies)) {
                        return hop;
                    }
                }
                return validHops.get(0);
            }
        }

        String realIp = request.getHeaders().getFirst("X-Real-IP");
        if (StringUtils.hasText(realIp) && !"unknown".equalsIgnoreCase(realIp.trim())) {
            return realIp.trim();
        }
        return remoteIp;
    }

    /**
     * 提取直连对端 IP。
     */
    public static String extractRemoteIp(ServerHttpRequest request) {
        InetSocketAddress address = request.getRemoteAddress();
        if (address == null) {
            return "unknown";
        }
        if (address.getAddress() != null) {
            return address.getAddress().getHostAddress();
        }
        String host = address.getHostString();
        return StringUtils.hasText(host) ? host : "unknown";
    }

    /**
     * 判断给定 IP 是否命中单 IP 或 CIDR 列表。
     */
    public static boolean matchesAny(String ip, List<String> patterns) {
        if (!StringUtils.hasText(ip) || "unknown".equalsIgnoreCase(ip) || patterns == null || patterns.isEmpty()) {
            return false;
        }
        for (String pattern : patterns) {
            if (matchesSingle(ip, pattern)) {
                return true;
            }
        }
        return false;
    }

    private static boolean matchesSingle(String ip, String pattern) {
        if (!StringUtils.hasText(pattern)) {
            return false;
        }
        String trimmed = pattern.trim();
        if (trimmed.equals(ip)) {
            return true;
        }
        int slashIdx = trimmed.indexOf('/');
        try {
            if (slashIdx < 0) {
                InetAddress target = InetAddress.getByName(ip);
                InetAddress rule = InetAddress.getByName(trimmed);
                return java.util.Arrays.equals(target.getAddress(), rule.getAddress());
            }
            String networkPart = trimmed.substring(0, slashIdx).trim();
            int prefixBits = Integer.parseInt(trimmed.substring(slashIdx + 1).trim());
            byte[] targetBytes = InetAddress.getByName(ip).getAddress();
            byte[] networkBytes = InetAddress.getByName(networkPart).getAddress();
            if (targetBytes.length != networkBytes.length) {
                return false;
            }
            int maxBits = targetBytes.length * 8;
            if (prefixBits < 0 || prefixBits > maxBits) {
                return false;
            }
            int fullBytes = prefixBits / 8;
            int remainderBits = prefixBits % 8;
            for (int i = 0; i < fullBytes; i++) {
                if (targetBytes[i] != networkBytes[i]) {
                    return false;
                }
            }
            if (remainderBits > 0) {
                int mask = (0xFF << (8 - remainderBits)) & 0xFF;
                return (targetBytes[fullBytes] & mask) == (networkBytes[fullBytes] & mask);
            }
            return true;
        } catch (UnknownHostException | NumberFormatException e) {
            return false;
        }
    }
}
