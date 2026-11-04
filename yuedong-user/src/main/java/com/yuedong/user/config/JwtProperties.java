package com.yuedong.user.config;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

@Data
@Component
@ConfigurationProperties(prefix = "yuedong.jwt")
public class JwtProperties {
    private String secret;
    private long expireMinutes = 10080;
}
