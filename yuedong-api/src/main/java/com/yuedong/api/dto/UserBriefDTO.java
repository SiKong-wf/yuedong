package com.yuedong.api.dto;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class UserBriefDTO {
    private Long id;
    private String username;
    private String nickname;
    private String avatar;
}
