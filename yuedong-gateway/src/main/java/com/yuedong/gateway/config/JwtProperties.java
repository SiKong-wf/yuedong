/*
 * 文件说明：JWT 配置属性 JwtProperties。
 * 所属层：yuedong-gateway 配置绑定。
 * 被调用方：JwtAuthFilter 读取 secret 校验 token。
 * 依赖：application.yml 中 yuedong.jwt.* 配置。
 */
package com.yuedong.gateway.config;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * {@code secret} 须与 yuedong-user 签发密钥一致；生产环境通过环境变量 {@code YUDONG_JWT_SECRET} 注入。
 */
@Data
@Component
@ConfigurationProperties(prefix = "yuedong.jwt")
public class JwtProperties {
    private String secret;
}
