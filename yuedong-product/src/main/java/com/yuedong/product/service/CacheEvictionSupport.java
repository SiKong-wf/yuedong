/*
 * 职责：统一管理事务提交后的缓存失效任务，避免数据库回滚后缓存被提前删除。
 * 所属层：service（事务支持组件）
 * 被谁调用：ProductService、OrderService 的商品分类列表、详情与库存缓存失效
 * 依赖：Spring TransactionSynchronizationManager
 */

package com.yuedong.product.service;

import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

/**
 * 事务提交后执行缓存失效。
 *
 * <p>有事务时注册 afterCommit 回调；无事务时直接执行，兼容超时关单等非事务调用路径。</p>
 */
@Component
public class CacheEvictionSupport {

    public void afterCommit(Runnable task) {
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    task.run();
                }
            });
            return;
        }
        task.run();
    }
}
