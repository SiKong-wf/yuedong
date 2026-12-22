/*
 * 职责：应用就绪后异步触发商品 ID 布隆过滤器首次预热，避免阻塞启动流程。
 * 所属层：config / lifecycle
 * 被谁调用：Spring Boot ApplicationRunner
 * 依赖：ProductBloomFilterService
 */

package com.yuedong.product.config;

import com.yuedong.product.service.ProductBloomFilterService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.stereotype.Component;

/**
 * 商品布隆过滤器启动预热器。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class ProductBloomWarmupRunner implements ApplicationRunner {

    private final ProductBloomFilterService productBloomFilterService;

    @Override
    public void run(ApplicationArguments args) {
        try {
            productBloomFilterService.warmupAsync();
        } catch (Exception e) {
            log.warn("启动阶段触发商品布隆过滤器异步预热失败，将保持 fail-open 放行", e);
        }
    }
}
