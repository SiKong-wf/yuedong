/*
 * 职责：yuedong-product 微服务启动入口，完成 Spring Boot 装配、Nacos 注册、定时任务开关与 Mapper 扫描。
 * 所属层：启动层（application）
 * 被谁调用：Spring Boot 运行时（独立 JVM 进程）
 * 依赖：MySQL（yuedong_product 库）、Redis/Redisson（分类缓存、商品列表缓存、重建锁、领券短锁）、Nacos 注册中心、yuedong-common 公共模块
 */

package com.yuedong.product;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 商品域微服务启动类，承载商品、优惠券、运动商品订单三块能力。
 *
 * <p>网关按 /api/products、/api/user-coupons、/api/orders、/api/admin/products、/api/admin/coupons
 * 路由到本服务（StripPrefix=1 去掉 /api 前缀后即下面各 Controller 的映射路径）。</p>
 *
 * <p>关键约束：@EnableScheduling 为 OrderService 的订单超时取消任务提供调度能力；
 * scanBasePackages 额外包含 com.yuedong.common，以复用 UserContext 过滤器、全局异常处理与统一返回体 R。</p>
 */
@EnableScheduling
@EnableDiscoveryClient
@SpringBootApplication(scanBasePackages = {"com.yuedong.product", "com.yuedong.common"})
@MapperScan("com.yuedong.product.mapper")
public class ProductApplication {
    /**
     * JVM 启动入口，端口 8084，启动后向 Nacos 注册为 yuedong-product。
     */
    public static void main(String[] args) {
        java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("Asia/Shanghai"));
        SpringApplication.run(ProductApplication.class, args);
    }
}
