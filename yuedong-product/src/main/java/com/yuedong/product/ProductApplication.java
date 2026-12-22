/*
 * 职责：yuedong-product 微服务启动入口，完成 Spring Boot 装配、Nacos 注册、定时任务开关与 Mapper 扫描。
 * 所属层：启动层（application）
 * 被谁调用：Spring Boot 运行时（独立 JVM 进程）
 * 依赖：MySQL（yuedong_product 库）、Redis/Redisson（多级缓存、布隆过滤器、Lua 预扣、Pub/Sub 失效广播）、RabbitMQ（异步领券、秒杀下单与延迟关单）、Nacos、yuedong-common
 */

package com.yuedong.product;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 承载商品、优惠券、运动商品订单与秒杀能力；网关按 /api/products、/api/user-coupons、/api/orders、
 * /api/seckill、/api/admin/products、/api/admin/coupons、/api/admin/seckill 经 StripPrefix=1 路由至本服务。
 *
 * <p>关键约束：@EnableScheduling 驱动订单超时取消、券/秒杀过期状态推进、布隆过滤器重建及异步预扣补偿任务；
 * scanBasePackages 额外包含 com.yuedong.common，以复用 UserContext 过滤器、全局异常处理与统一返回体 R。</p>
 */
@EnableScheduling
@EnableDiscoveryClient
@SpringBootApplication(scanBasePackages = {"com.yuedong.product", "com.yuedong.common"})
@MapperScan("com.yuedong.product.mapper")
public class ProductApplication {
    public static void main(String[] args) {
        java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("Asia/Shanghai"));
        SpringApplication.run(ProductApplication.class, args);
    }
}
