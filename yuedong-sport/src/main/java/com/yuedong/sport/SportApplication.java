/**
 * 文件说明：运动服务启动类（应用入口层）。
 * 职责：启动 Spring Boot 应用，开启服务注册发现与 Mapper 扫描。
 * 被谁调用：由启动脚本或容器直接拉起，无上层业务调用方。
 * 依赖：Nacos 注册中心、yuedong-common（统一异常、用户上下文过滤器）。
 */
package com.yuedong.sport;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;

/**
 * 运动服务启动类。
 * 包扫描覆盖 com.yuedong.common，以复用其中的用户上下文过滤器与全局异常处理。
 */
@EnableDiscoveryClient
@SpringBootApplication(scanBasePackages = {"com.yuedong.sport", "com.yuedong.common"})
@MapperScan("com.yuedong.sport.mapper")
public class SportApplication {
    /** 应用入口。 */
    public static void main(String[] args) {
        SpringApplication.run(SportApplication.class, args);
    }
}
