/**
 * 文件说明：OSS 客户端配置类（config 层）。
 * 职责：创建全局唯一的 OSSClient，容器关闭时调用 shutdown 释放连接。
 * 被谁调用：Spring 容器启动时创建，OssStorageService 注入使用。
 * 依赖：OssProperties、阿里云 OSS SDK。
 */
package com.yuedong.user.config;

import com.aliyun.oss.OSSClient;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * OSS 客户端配置。
 * 说明：OSSClient 内部维护 HTTP 连接池，必须作为单例复用；destroyMethod=shutdown
 * 保证应用停止时关闭连接池，避免线程与连接泄漏。
 */
@Configuration
public class OssConfig {

    /**
     * 创建 OSSClient Bean。
     */
    @Bean(destroyMethod = "shutdown")
    public OSSClient ossClient(OssProperties properties) {
        return new OSSClient(properties.getEndpoint(),
                properties.getAccessKeyId(), properties.getAccessKeySecret());
    }
}
