/*
 * MyBatis-Plus 全局配置。
 * 职责：注册分页内部拦截器，使 ServiceImpl#page / lambdaQuery().page 真正拼接 LIMIT。
 * 所属层：config。
 * 被谁调用：MyBatis-Plus 在执行分页查询时自动应用，无业务代码显式调用。
 * 依赖：MyBatis-Plus 分页插件。
 */
package com.yuedong.points.config;

import com.baomidou.mybatisplus.annotation.DbType;
import com.baomidou.mybatisplus.extension.plugins.MybatisPlusInterceptor;
import com.baomidou.mybatisplus.extension.plugins.inner.PaginationInnerInterceptor;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * MyBatis-Plus 分页配置。
 *
 * <p>约束：{@code maxLimit=100} 与公共 {@code PageQuery#pageSize()} 的上限保持一致，
 * 作为最后一道防线防止调用方传入超大 pageSize 拖垮数据库；缺少该拦截器时分页参数会被静默忽略，
 * 接口将退化为全表返回。
 */
@Configuration
public class MybatisPlusConfig {
    /**
     * 构建拦截器链，当前仅包含 MySQL 方言的分页拦截器（单页上限 100 条）。
     */
    @Bean
    public MybatisPlusInterceptor mybatisPlusInterceptor() {
        MybatisPlusInterceptor interceptor = new MybatisPlusInterceptor();
        PaginationInnerInterceptor pagination = new PaginationInnerInterceptor(DbType.MYSQL);
        pagination.setMaxLimit(100L);
        interceptor.addInnerInterceptor(pagination);
        return interceptor;
    }
}
