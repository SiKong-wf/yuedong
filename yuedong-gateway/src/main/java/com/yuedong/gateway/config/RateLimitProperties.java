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
 * 集中配置网关各层限流阈值、可信代理与内网旁路白名单。
 */
@Data
@Component
@ConfigurationProperties(prefix = "yuedong.rate-limit")
public class RateLimitProperties {

    private boolean enabled = true;

    /**
     * 受信任反向代理 IP/CIDR 列表；仅直连来源命中时才解析 X-Forwarded-For / X-Real-IP，
     * 默认空列表以防客户端伪造 IP 绕过限流。
     */
    private List<String> trustedProxies = new ArrayList<>();

    /**
     * 跳过 Layer 1 边缘 IP 防洪的内网白名单（如 AI Agent 节点）；跳过后仍受 JWT 与 userId 主体限流约束。
     */
    private List<String> edgeBypassIps = new ArrayList<>();

    /** 配置非空时，携带匹配 X-Internal-Source-Token 的内部回调跳过 Layer 1 边缘 IP 防洪。 */
    private String internalSourceToken = "";

    /** Layer 1（-300）：边缘宽松 IP 防洪令牌桶，仅防暴力洪水，避免误伤公司 NAT 办公网。 */
    private BucketRule edgeIp = BucketRule.of(200, 40.0);

    /** Layer 3（-100）：登录接口 IP 维度宽松令牌桶；防暴力猜密码由 yuedong-user 按用户名连续失败锁定承担。 */
    private BucketRule login = BucketRule.of(20, 1.0);

    /** Layer 3（-100）：注册接口 IP 维度严格令牌桶。 */
    private BucketRule register = BucketRule.of(5, 10.0 / 3600.0);

    /** Layer 3（-100）：AI 教练对话接口速率令牌桶。 */
    private BucketRule aiChat = BucketRule.of(5, 10.0 / 60.0);

    /** Layer 3（-100）：单用户同时允许的 AI 对话 / SSE 最大并发数。 */
    private int aiMaxConcurrent = 2;

    /** AI 并发槽位在 Redis ZSet 中的兜底过期秒数，防节点异常崩溃导致槽位永久残留。 */
    private int aiConcurrentTtlSeconds = 180;

    /** Layer 3（-100）：前端异步回执轮询（秒杀结果、领券回执）独立轻读令牌桶。 */
    private BucketRule poll = BucketRule.of(40, 4.0);

    /** Layer 3（-100）：常规 GET 只读接口令牌桶。 */
    private BucketRule read = BucketRule.of(60, 3.0);

    /** Layer 3（-100）：默认写接口及综合接口令牌桶。 */
    private BucketRule api = BucketRule.of(30, 2.0);

    /** Layer 4（-50）：同用户同场秒杀防连点冷却秒数。 */
    private long seckillCooldownSeconds = 2L;

    /** Layer 4（-50）：同用户同张优惠券模板防连点冷却秒数。 */
    private long couponCooldownSeconds = 2L;

    @Data
    public static class BucketRule {
        /** 桶容量（瞬时突发上限）。 */
        private int capacity = 30;

        private double refillPerSecond = 2.0;

        public static BucketRule of(int capacity, double refillPerSecond) {
            BucketRule rule = new BucketRule();
            rule.setCapacity(capacity);
            rule.setRefillPerSecond(refillPerSecond);
            return rule;
        }
    }
}
