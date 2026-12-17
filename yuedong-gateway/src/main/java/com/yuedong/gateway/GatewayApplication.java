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
 * 网关服务启动类。
 *
 * <p>@EnableDiscoveryClient 从 Nacos 拉取下游服务实例，配合 application.yml 中的 lb:// 路由转发；
 * scanBasePackages 限定为 com.yuedong.gateway，只加载本模块组件。</p>
 */
@EnableDiscoveryClient
@SpringBootApplication(scanBasePackages = "com.yuedong.gateway")
public class GatewayApplication {
    /**
     * 启动网关应用。
     */
    public static void main(String[] args) {
        java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("Asia/Shanghai"));
        SpringApplication.run(GatewayApplication.class, args);
    }
}
