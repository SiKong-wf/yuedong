/*
 * 文件说明：网关限流配置属性 RateLimitProperties。
 * 所属层：yuedong-gateway 配置绑定。
 * 被调用方：EdgeRateLimitFilter、RateLimitFilter、SeckillRateLimitFilter。
 * 依赖：application.yml 中 yuedong.rate-limit.* 配置。
 */
package com.yuedong.gateway.config;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;

/**
 * 网关分级限流与可信代理配置。
 *
 * <p>集中管理四层限流阈值与可信代理白名单，避免在过滤器代码中硬编码数字，
 * 后续接入 Nacos 配置中心后可直接热更新。</p>
 */
@Data
@Component
@ConfigurationProperties(prefix = "yuedong.rate-limit")
public class RateLimitProperties {

    /**
     * 限流总开关。
     */
    private boolean enabled = true;

    /**
     * 受信任反向代理 IP 或 CIDR 列表（如 Nginx 内网段 10.0.0.0/8）。
     * 仅当直连来源命中该列表时才解析 X-Forwarded-For / X-Real-IP，默认空列表以防客户端伪造 IP 绕过限流。
     */
    private List<String> trustedProxies = new ArrayList<>();

    /**
     * 跳过第一层边缘 IP 防洪的内网白名单（如 AI Coach Agent 节点 IP 或网段）。
     * 跳过边缘防洪后仍会经过 JWT 认证与按 userId 的主体限流。
     */
    private List<String> edgeBypassIps = new ArrayList<>();

    /**
     * 可选内部服务源令牌：配置非空时，携带匹配 X-Internal-Source-Token 的内部回调（如 Agent）跳过边缘 IP 防洪。
     */
    private String internalSourceToken = "";

    /**
     * Layer 1（-300）：边缘宽松 IP 防洪令牌桶，仅防暴力洪水，不误伤公司 NAT 办公网（默认突发 200，持续 40 req/s）。
     */
    private BucketRule edgeIp = BucketRule.of(200, 40.0);

    /**
     * Layer 3（-100）：登录接口 IP 维度宽松令牌桶（默认突发 20，持续 1 req/s ≈ 60 次/分）；
     * 防暴力猜密码由 yuedong-user 按用户名统计连续失败锁定承担。
     */
    private BucketRule login = BucketRule.of(20, 1.0);

    /**
     * Layer 3（-100）：注册接口 IP 维度严格令牌桶（默认突发 5，持续约 10 次/小时）。
     */
    private BucketRule register = BucketRule.of(5, 10.0 / 3600.0);

    /**
     * Layer 3（-100）：AI 教练对话接口速率令牌桶（默认突发 5，持续 10 次/分）。
     */
    private BucketRule aiChat = BucketRule.of(5, 10.0 / 60.0);

    /**
     * Layer 3（-100）：单用户同时允许进行的 AI 对话 / SSE 最大并发数。
     */
    private int aiMaxConcurrent = 2;

    /**
     * AI 并发槽位在 Redis ZSet 中的兜底过期秒数，防止节点异常崩溃造成槽位永久残留。
     */
    private int aiConcurrentTtlSeconds = 180;

    /**
     * Layer 3（-100）：前端异步回执轮询接口独立轻读令牌桶（秒杀结果、领券回执）。
     */
    private BucketRule poll = BucketRule.of(40, 4.0);

    /**
     * Layer 3（-100）：常规 GET 只读接口令牌桶。
     */
    private BucketRule read = BucketRule.of(60, 3.0);

    /**
     * Layer 3（-100）：默认写接口及综合接口令牌桶。
     */
    private BucketRule api = BucketRule.of(30, 2.0);

    /**
     * Layer 4（-50）：同一用户对同一场秒杀活动的防连点冷却秒数。
     */
    private long seckillCooldownSeconds = 2L;

    /**
     * Layer 4（-50）：同一用户对同一张优惠券模板的防连点冷却秒数。
     */
    private long couponCooldownSeconds = 2L;

    /**
     * 令牌桶单条规则配置。
     */
    @Data
    public static class BucketRule {
        /**
         * 桶容量（允许的瞬时突发请求数）。
         */
        private int capacity = 30;

        /**
         * 每秒补充的令牌数。
         */
        private double refillPerSecond = 2.0;

        public static BucketRule of(int capacity, double refillPerSecond) {
            BucketRule rule = new BucketRule();
            rule.setCapacity(capacity);
            rule.setRefillPerSecond(refillPerSecond);
            return rule;
        }
    }
}
