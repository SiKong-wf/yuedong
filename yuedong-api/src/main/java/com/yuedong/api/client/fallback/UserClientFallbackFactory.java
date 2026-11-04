package com.yuedong.api.client.fallback;

import com.yuedong.api.client.UserClient;
import com.yuedong.api.dto.UserBriefDTO;
import lombok.extern.slf4j.Slf4j;
import org.springframework.cloud.openfeign.FallbackFactory;
import org.springframework.stereotype.Component;

import java.util.Collections;
import java.util.List;

@Slf4j
@Component
public class UserClientFallbackFactory implements FallbackFactory<UserClient> {
    @Override
    public UserClient create(Throwable cause) {
        log.error("查询用户服务失败", cause);
        return (ids, internalToken) -> Collections.emptyList();
    }
}
