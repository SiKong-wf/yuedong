package com.yuedong.api.client;

import com.yuedong.api.client.fallback.UserClientFallbackFactory;
import com.yuedong.api.dto.UserBriefDTO;
import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;

import java.util.List;

@FeignClient(name = "yuedong-user", contextId = "userClient",
        fallbackFactory = UserClientFallbackFactory.class)
public interface UserClient {

    @GetMapping("/internal/users")
    List<UserBriefDTO> listByIds(@RequestParam("ids") List<Long> ids,
                                 @RequestHeader("X-Internal-Token") String internalToken);
}
