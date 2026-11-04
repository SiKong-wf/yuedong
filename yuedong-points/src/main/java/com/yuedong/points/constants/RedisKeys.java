package com.yuedong.points.constants;

public interface RedisKeys {
    String PREFIX = "yuedong:";
    String BOARD_TOTAL = PREFIX + "board:total:";
    String DAILY_TOTAL = PREFIX + "points:daily:total:";
    String DAILY_TYPE = PREFIX + "points:daily:type:";
    String SIGN = PREFIX + "sign:";
}
