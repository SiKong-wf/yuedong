/*
 * 文件说明：登录失败锁定配置属性 LoginLockProperties。
 * 所属层：yuedong-user 配置绑定。
 * 被调用方：LoginAttemptService。
 * 依赖：application.yml 中 yuedong.login-lock.* 配置。
 */
package com.yuedong.user.config;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * 按用户名统计密码连续失败并临时锁定的配置项。
 *
 * <p>配合网关宽松的登录 IP 令牌桶，既避免公司 NAT 办公网正常员工集中登录被误伤，
 * 又能有效拦截多 IP 代理池针对单个账号的暴力撞库。</p>
 */
@Data
@Component
@ConfigurationProperties(prefix = "yuedong.login-lock")
public class LoginLockProperties {

    /**
     * 是否启用按用户名失败锁定。
     */
    private boolean enabled = true;

    /**
     * 允许连续失败的最大次数，达到该次数立即锁定账号。
     */
    private int maxAttempts = 5;

    /**
     * 连续失败计数统计窗口（分钟）。
     */
    private long failWindowMinutes = 10L;

    /**
     * 触发锁定后的临时锁定时长（分钟）。
     */
    private long lockMinutes = 10L;
}
