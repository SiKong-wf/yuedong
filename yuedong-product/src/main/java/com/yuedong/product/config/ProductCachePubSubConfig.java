/*
 * 职责：订阅商品详情失效 Redis Pub/Sub 频道，实现多实例部署下紧急下架/改价时 Caffeine L1 毫秒级全集群失效。
 * 所属层：config
 * 被谁调用：Spring Boot 自动装配，收到 Redis 广播消息后回调 ProductCacheService
 * 依赖：RedisConnectionFactory、ProductCacheService
 */

package com.yuedong.product.config;

import com.yuedong.product.service.ProductCacheService;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.data.redis.connection.RedisConnectionFactory;
import org.springframework.data.redis.listener.ChannelTopic;
import org.springframework.data.redis.listener.RedisMessageListenerContainer;

import java.nio.charset.StandardCharsets;

/**
 * 商品详情本地缓存跨节点失效 Pub/Sub 监听配置。
 */
@Configuration
public class ProductCachePubSubConfig {

    @Bean
    public RedisMessageListenerContainer productCacheEvictListenerContainer(
            RedisConnectionFactory connectionFactory,
            ProductCacheService productCacheService) {
        RedisMessageListenerContainer container = new RedisMessageListenerContainer();
        container.setConnectionFactory(connectionFactory);
        container.addMessageListener(
                (message, pattern) -> productCacheService.handleDetailEvictMessage(
                        new String(message.getBody(), StandardCharsets.UTF_8)),
                new ChannelTopic(ProductCacheService.DETAIL_EVICT_CHANNEL));
        return container;
    }
}
