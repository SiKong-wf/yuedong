/**
 * 文件说明：JWT 签发配置类（config 层）。
 * 职责：绑定 yuedong.jwt.* 配置项，供 UserService 签发 token 时使用。
 * 被谁调用：Spring 容器自动绑定，UserService 读取。
 * 依赖：无业务依赖，仅依赖 application.yml 中的配置。
 */
package com.yuedong.user.config;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * JWT 配置项。
 * 关键约束：secret 必须与网关 JwtAuthFilter 使用的密钥完全一致，否则本服务签发的
 * token 无法通过网关校验；expireMinutes 默认 10080 分钟（7 天）。
 */
@Data
@Component
@ConfigurationProperties(prefix = "yuedong.jwt")
public class JwtProperties {
    /** 签名密钥，需与网关保持一致。 */
    private String secret;
    /** token 有效期，单位分钟，默认 7 天。 */
    private long expireMinutes = 10080;
}
