/*
 * 积分服务（yuedong-points）启动类。
 * 职责：启动 Spring Boot 应用，装配注解驱动的扫描范围（本服务 + common + api 公共模块）。
 * 所属层：config（引导层），服务端口 8083，注册到 Nacos 供网关 lb://yuedong-points 调用。
 * 被谁调用：Spring Boot 运行时；网关按 /api/points/**、/api/sign-records/**、/api/boards/**、/api/admin/seasons/** 转发。
 * 依赖：MySQL(yuedong_points)、Redis(积分日计数/签到 BitMap/赛季榜 ZSet)、RabbitMQ(运动事件)、Nacos、yuedong-user(Feign 内部接口)。
 */
package com.yuedong.points;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;
import org.springframework.cloud.openfeign.EnableFeignClients;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 关键约束：
 * <ul>
 *   <li>{@code @EnableScheduling} 支撑六个定时任务：榜单补偿队列刷新（BoardService#flushBoardChanges，每秒）、
 *       赛季榜每日 03:00 重建（BoardService#rebuildCurrentSeason）、
 *       签到表与位图每日 03:20 对账（SignReconcileService#reconcileDaily）、
 *       已结束赛季每日 03:40 归档（BoardArchiveService#archiveEndedSeasons）、
 *       签到记录每月 1 号 04:00 清理（SignRecordCleanupService#cleanupMonthly）、
 *       死信队列每 10 分钟巡检（DlqHealthCheck#check）；</li>
 *   <li>{@code @EnableFeignClients} 只扫描公共 api 包，用于调用 yuedong-user 的内部用户接口补全榜单昵称；</li>
 *   <li>{@code scanBasePackages} 必须包含 common/api，否则统一返回体、用户上下文、事件 DTO 无法注入。</li>
 * </ul>
 */
@EnableScheduling
@EnableDiscoveryClient
@EnableFeignClients(basePackages = "com.yuedong.api.client")
@SpringBootApplication(scanBasePackages = {"com.yuedong.points", "com.yuedong.common", "com.yuedong.api"})
@MapperScan("com.yuedong.points.mapper")
public class PointsApplication {
    public static void main(String[] args) {
        java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("Asia/Shanghai"));
        SpringApplication.run(PointsApplication.class, args);
    }
}
