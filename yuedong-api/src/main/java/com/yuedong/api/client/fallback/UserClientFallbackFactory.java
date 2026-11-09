/*
 * 文件说明：UserClient 的降级工厂。
 * 所属层：yuedong-api 跨服务调用契约（容错）。
 * 被调用方：OpenFeign 在调用 yuedong-user 失败时回调。
 * 依赖：UserClient、UserBriefDTO。
 */
package com.yuedong.api.client.fallback;

import com.yuedong.api.client.UserClient;
import com.yuedong.api.dto.UserBriefDTO;
import lombok.extern.slf4j.Slf4j;
import org.springframework.cloud.openfeign.FallbackFactory;
import org.springframework.stereotype.Component;

import java.util.Collections;
import java.util.List;

/**
 * UserClient 降级工厂。
 *
 * <p>用户服务超时或不可用时记录错误日志并返回空列表，保证榜单等调用方主流程可用；
 * 调用方需自行处理空列表（例如榜单中用户昵称缺失）。</p>
 */
@Slf4j
@Component
public class UserClientFallbackFactory implements FallbackFactory<UserClient> {
    /**
     * 创建降级实现。
     *
     * @param cause 触发降级的异常
     * @return 始终返回空列表的 UserClient 代理
     */
    @Override
    public UserClient create(Throwable cause) {
        log.error("查询用户服务失败", cause);
        return (ids, internalToken) -> Collections.emptyList();
    }
}
