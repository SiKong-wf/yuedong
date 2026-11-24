/**
 * 文件说明：OSS 对象存储服务（service 层）。
 * 职责：校验头像文件并上传到阿里云 OSS，生成公共访问 URL，按 URL 删除旧头像。
 * 被谁调用：UserService。
 * 依赖：OSSClient、OssProperties。
 */
package com.yuedong.user.service;

import com.aliyun.oss.OSSClient;
import com.aliyun.oss.model.ObjectMetadata;
import com.yuedong.common.exception.BizException;
import com.yuedong.user.config.OssProperties;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;
import org.springframework.web.multipart.MultipartFile;

import javax.imageio.ImageIO;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

/**
 * 头像存储服务。
 * 约束：头像大小不超过 2MB，仅支持 jpeg/png/webp；对象设置一年缓存，配合 UUID 文件名避免覆盖。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class OssStorageService {

    /** 单张头像大小上限：2MB。 */
    private static final long MAX_AVATAR_SIZE = 2L * 1024 * 1024;
    /** 允许的 contentType 与对应扩展名。 */
    private static final Map<String, String> CONTENT_TYPE_EXTENSIONS = Map.of(
            "image/jpeg", "jpg",
            "image/png", "png",
            "image/webp", "webp");
    private static final String CACHE_CONTROL = "public, max-age=31536000";

    private final OSSClient ossClient;
    private final OssProperties ossProperties;

    /**
     * 上传头像并返回可公共访问的完整 URL。
     * 校验顺序：非空 → 大小 → contentType → 图片内容，任一不通过抛业务异常。
     */
    public String uploadAvatar(MultipartFile file) {
        if (file == null || file.isEmpty()) {
            throw new BizException("请选择头像文件");
        }
        if (file.getSize() > MAX_AVATAR_SIZE) {
            throw new BizException("头像大小不能超过2MB");
        }
        String contentType = file.getContentType() == null
                ? "" : file.getContentType().toLowerCase(Locale.ROOT);
        String ext = CONTENT_TYPE_EXTENSIONS.get(contentType);
        if (ext == null) {
            throw new BizException("头像仅支持 jpg、png、webp 格式");
        }
        byte[] bytes;
        try {
            bytes = file.getBytes();
        } catch (IOException e) {
            throw new BizException("头像读取失败，请重试");
        }
        validateImage(contentType, bytes);

        String key = avatarDir() + "/" + LocalDate.now().format(DateTimeFormatter.ofPattern("yyyy/MM"))
                + "/" + UUID.randomUUID().toString().replace("-", "") + "." + ext;
        ObjectMetadata metadata = new ObjectMetadata();
        metadata.setContentLength(bytes.length);
        metadata.setContentType(contentType);
        metadata.setCacheControl(CACHE_CONTROL);
        ossClient.putObject(ossProperties.getBucket(), key,
                new ByteArrayInputStream(bytes), metadata);
        return publicBaseUrl() + "/" + key;
    }

    /**
     * 按公共访问 URL 删除头像对象。
     * 仅处理本 Bucket、本头像目录下的 URL；删除失败只记录告警，不影响主流程。
     */
    public void deleteByUrl(String url) {
        if (!StringUtils.hasText(url)) {
            return;
        }
        String baseUrl = publicBaseUrl();
        if (!url.startsWith(baseUrl) || !url.contains("/" + avatarDir() + "/")) {
            return;
        }
        String key = url.substring(baseUrl.length());
        if (key.startsWith("/")) {
            key = key.substring(1);
        }
        try {
            ossClient.deleteObject(ossProperties.getBucket(), key);
        } catch (Exception e) {
            log.warn("删除旧头像失败，key={}", key, e);
        }
    }

    /**
     * 校验图片内容，防止伪造 contentType 上传非图片文件。
     * JDK 自带 ImageIO 不支持 webp，故 webp 校验文件头；其余格式交由 ImageIO 解码。
     */
    private void validateImage(String contentType, byte[] bytes) {
        if ("image/webp".equals(contentType)) {
            if (!isWebp(bytes)) {
                throw new BizException("头像文件内容无效");
            }
            return;
        }
        try {
            if (ImageIO.read(new ByteArrayInputStream(bytes)) == null) {
                throw new BizException("头像文件内容无效");
            }
        } catch (IOException e) {
            throw new BizException("头像文件内容无效");
        }
    }

    /**
     * 判断字节流是否具备 WebP 文件头（RIFF....WEBP）。
     */
    private boolean isWebp(byte[] bytes) {
        return bytes.length > 12
                && bytes[0] == 'R' && bytes[1] == 'I' && bytes[2] == 'F' && bytes[3] == 'F'
                && bytes[8] == 'W' && bytes[9] == 'E' && bytes[10] == 'B' && bytes[11] == 'P';
    }

    /**
     * 头像目录，去掉首尾斜杠，空值回退 avatars。
     */
    private String avatarDir() {
        String dir = StringUtils.hasText(ossProperties.getAvatarDir())
                ? ossProperties.getAvatarDir().trim() : "avatars";
        while (dir.startsWith("/")) {
            dir = dir.substring(1);
        }
        while (dir.endsWith("/")) {
            dir = dir.substring(0, dir.length() - 1);
        }
        return dir.isEmpty() ? "avatars" : dir;
    }

    /**
     * 公共访问基址，去掉末尾斜杠。
     */
    private String publicBaseUrl() {
        String baseUrl = ossProperties.getPublicBaseUrl();
        if (!StringUtils.hasText(baseUrl)) {
            throw new BizException("OSS 访问地址未配置");
        }
        return baseUrl.endsWith("/") ? baseUrl.substring(0, baseUrl.length() - 1) : baseUrl;
    }
}
