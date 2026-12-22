/**
 * 文件说明：MyBatis-Plus 配置（config 层）。
 * 职责：注册分页插件，使用户分页查询走物理分页并返回正确 total。
 * 被谁调用：Spring 容器自动装配，Service 中 Page 查询生效。
 * 依赖：MyBatis-Plus 分页插件。
 */
package com.yuedong.user.config;

import com.baomidou.mybatisplus.annotation.DbType;
import com.baomidou.mybatisplus.extension.plugins.MybatisPlusInterceptor;
import com.baomidou.mybatisplus.extension.plugins.inner.PaginationInnerInterceptor;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * 约束：单页最大 100 条，防止前端传入超大 pageSize 拖垮数据库。
 */
@Configuration
public class MybatisPlusConfig {
    @Bean
    public MybatisPlusInterceptor mybatisPlusInterceptor() {
        MybatisPlusInterceptor interceptor = new MybatisPlusInterceptor();
        PaginationInnerInterceptor pagination = new PaginationInnerInterceptor(DbType.MYSQL);
        pagination.setMaxLimit(100L);
        interceptor.addInnerInterceptor(pagination);
        return interceptor;
    }
}
