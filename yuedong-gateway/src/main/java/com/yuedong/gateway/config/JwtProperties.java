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
 * JWT 配置。
 *
 * <p>绑定 yuedong.jwt 前缀，secret 必须与 yuedong-user 签发 token 使用的密钥一致；
 * 生产环境通过环境变量 YUDONG_JWT_SECRET 注入，不要写死在配置文件中。</p>
 */
@Data
@Component
@ConfigurationProperties(prefix = "yuedong.jwt")
public class JwtProperties {
    private String secret;
}
