package com.yuedong.product.config;

import org.redisson.spring.starter.RedissonAutoConfigurationCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class RedissonConfig {
    /** 未设置 REDIS_PASSWORD 时，Redisson 会把空串当成需要执行 AUTH 的密码。 */
    @Bean
    RedissonAutoConfigurationCustomizer normalizeEmptyPassword() {
        return config -> {
            if (config.isClusterConfig() || config.isSentinelConfig()) return;
            var server = config.useSingleServer();
            if ("".equals(server.getPassword())) server.setPassword(null);
        };
    }
}
