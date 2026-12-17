/**
 * 文件说明：运动服务启动类（应用入口层）。
 * 职责：启动 Spring Boot 应用，开启服务注册发现、Mapper 扫描与定时任务。
 * 被谁调用：由启动脚本或容器直接拉起，无上层业务调用方。
 * 依赖：Nacos 注册中心、yuedong-common（统一异常、用户上下文过滤器）。
 */
package com.yuedong.sport;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 运动服务启动类。
 * 包扫描覆盖 com.yuedong.common，以复用其中的用户上下文过滤器与全局异常处理。
 *
 * <p>{@code @EnableScheduling} 支撑发件箱任务：每 2 秒投递待发消息（OutboxTask#relay）、
 * 每天 05:00 清理已发历史并巡检失败消息（OutboxTask#cleanup）。
 */
@EnableDiscoveryClient
@EnableScheduling
@SpringBootApplication(scanBasePackages = {"com.yuedong.sport", "com.yuedong.common"})
@MapperScan("com.yuedong.sport.mapper")
public class SportApplication {
    /** 应用入口。 */
    public static void main(String[] args) {
        java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("Asia/Shanghai"));
        SpringApplication.run(SportApplication.class, args);
    }
}
