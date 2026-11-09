/*
 * 职责：MyBatis-Plus 全局插件配置，注册分页拦截器并限制单页最大条数。
 * 所属层：config
 * 被谁调用：Spring 容器启动时加载，对本服务全部 Mapper 的分页查询生效
 * 依赖：MyBatis-Plus（PaginationInnerInterceptor）
 */

package com.yuedong.product.config;

import com.baomidou.mybatisplus.annotation.DbType;
import com.baomidou.mybatisplus.extension.plugins.MybatisPlusInterceptor;
import com.baomidou.mybatisplus.extension.plugins.inner.PaginationInnerInterceptor;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * MyBatis-Plus 全局配置，仅注册分页内部拦截器。
 *
 * <p>数据库类型固定为 MySQL，单页上限 100 条；商品列表、我的优惠券、订单列表的分页查询都依赖该插件，
 * 缺少该 Bean 时 Page 查询会退化为全量查询。</p>
 */
@Configuration
public class MybatisPlusConfig {
    /**
     * 构建 MyBatis-Plus 拦截器链，供 MyBatis 自动织入 SQL 执行流程。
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
