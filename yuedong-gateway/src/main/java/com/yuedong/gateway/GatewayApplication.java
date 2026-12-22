/*
 * 文件说明：网关启动类 GatewayApplication。
 * 所属层：yuedong-gateway 应用入口。
 * 被调用方：Spring Boot 启动时加载。
 * 依赖：Nacos 服务发现、Spring Cloud Gateway。
 */
package com.yuedong.gateway;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;

/**
 * 限定 {@code scanBasePackages} 仅扫描网关模块，避免加载 {@code yuedong-common} 中的 Servlet 组件。
 */
@EnableDiscoveryClient
@SpringBootApplication(scanBasePackages = "com.yuedong.gateway")
public class GatewayApplication {
    public static void main(String[] args) {
        java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("Asia/Shanghai"));
        SpringApplication.run(GatewayApplication.class, args);
    }
}
