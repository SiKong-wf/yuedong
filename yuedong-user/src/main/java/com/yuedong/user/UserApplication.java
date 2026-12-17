/**
 * 文件说明：用户服务启动类（应用入口层）。
 * 职责：启动 Spring Boot 应用，开启服务注册发现与 Mapper 扫描，并注册全局密码编码器。
 * 被谁调用：由启动脚本或容器直接拉起，无上层业务调用方。
 * 依赖：Nacos 注册中心、yuedong-common（统一异常、用户上下文过滤器、JWT 工具）。
 */
package com.yuedong.user;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;
import org.springframework.context.annotation.Bean;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;

/**
 * 用户服务启动类。
 * 包扫描同时覆盖 com.yuedong.common，以复用其中的全局异常处理与用户上下文过滤器；
 * Mapper 仅扫描本服务 mapper 包，避免误加载其他服务的 Mapper。
 */
@EnableDiscoveryClient
@SpringBootApplication(scanBasePackages = {"com.yuedong.user", "com.yuedong.common"})
@MapperScan("com.yuedong.user.mapper")
public class UserApplication {

    /** 应用入口。 */
    public static void main(String[] args) {
        java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("Asia/Shanghai"));
        SpringApplication.run(UserApplication.class, args);
    }

    /**
     * 注册全局密码编码器。
     * 统一使用 BCrypt，保证注册时的加密与登录时的校验算法一致。
     */
    @Bean
    public PasswordEncoder passwordEncoder() {
        return new BCryptPasswordEncoder();
    }
}
