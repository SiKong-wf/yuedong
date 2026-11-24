/**
 * 文件说明：阿里云 OSS 配置类（config 层）。
 * 职责：绑定 yuedong.oss.* 配置项，供 OssConfig 与 OssStorageService 使用。
 * 被谁调用：Spring 容器自动绑定。
 * 依赖：application.yml 中的 yuedong.oss 配置。
 */
package com.yuedong.user.config;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * OSS 配置项。
 * 关键约束：accessKeyId/accessKeySecret 从系统环境变量 ALIYUN_ACCESSKEY_ID、
 * ALIYUN_ACCESSKEY_SECRET 注入，不得硬编码到代码或提交到仓库。
 */
@Data
@Component
@ConfigurationProperties(prefix = "yuedong.oss")
public class OssProperties {
    /** 地域节点，例如 oss-cn-beijing.aliyuncs.com。 */
    private String endpoint;
    /** Bucket 名称。 */
    private String bucket;
    /** 访问密钥 ID，来自环境变量 ALIYUN_ACCESSKEY_ID。 */
    private String accessKeyId;
    /** 访问密钥 Secret，来自环境变量 ALIYUN_ACCESSKEY_SECRET。 */
    private String accessKeySecret;
    /** 公共访问基址，用于拼接头像完整 URL。 */
    private String publicBaseUrl;
    /** 头像存储目录前缀，默认 avatars。 */
    private String avatarDir = "avatars";
}
