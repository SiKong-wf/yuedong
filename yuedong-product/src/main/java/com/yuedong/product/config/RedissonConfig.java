package com.yuedong.product.config;

import org.redisson.Redisson;
import org.redisson.api.RedissonClient;
import org.redisson.config.Config;
import org.springframework.boot.autoconfigure.data.redis.RedisProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.util.StringUtils;

/**
 * 显式构建 RedissonClient（仅用于分布式锁与布隆过滤器），让 StringRedisTemplate 保留
 * Spring Boot 原生 Lettuce 多路复用连接，避免高并发 Lua 秒杀热路径走 RedissonConnectionFactory 产生额外开销。
 */
@Configuration
public class RedissonConfig {

    @Bean(destroyMethod = "shutdown")
    public RedissonClient redissonClient(RedisProperties redisProperties) {
        Config config = new Config();
        String schema = redisProperties.getSsl() != null && redisProperties.getSsl().isEnabled()
                ? "rediss://" : "redis://";
        String address = schema + redisProperties.getHost() + ":" + redisProperties.getPort();
        var single = config.useSingleServer()
                .setAddress(address)
                .setDatabase(redisProperties.getDatabase())
                .setConnectionMinimumIdleSize(4)
                .setConnectionPoolSize(16);
        if (StringUtils.hasText(redisProperties.getPassword())) {
            single.setPassword(redisProperties.getPassword());
        }
        if (redisProperties.getTimeout() != null) {
            single.setTimeout((int) redisProperties.getTimeout().toMillis());
        }
        return Redisson.create(config);
    }
}
