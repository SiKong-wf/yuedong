/*
 * 职责：提供有界缓存重建线程池，避免分类商品缓存异步重建无限排队。
 * 所属层：config（Spring 配置）
 * 被谁调用：ProductListCacheService 提交异步重建任务
 * 依赖：Spring ThreadPoolTaskExecutor
 */

package com.yuedong.product.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;

import java.util.concurrent.ThreadPoolExecutor;

/**
 * 缓存重建异步执行器配置。
 *
 * <p>核心线程 2、最大线程 4、等待队列 50；队列满时拒绝任务，由缓存服务记录日志并跳过重建，
 * 不能影响商品查询主流程。</p>
 */
@Configuration
public class CacheRebuildConfig {

    @Bean(name = "cacheRebuildExecutor")
    public ThreadPoolTaskExecutor cacheRebuildExecutor() {
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(2);
        executor.setMaxPoolSize(4);
        executor.setQueueCapacity(50);
        executor.setThreadNamePrefix("cache-rebuild-");
        executor.setRejectedExecutionHandler(new ThreadPoolExecutor.AbortPolicy());
        executor.setWaitForTasksToCompleteOnShutdown(true);
        executor.setAwaitTerminationSeconds(10);
        return executor;
    }
}
