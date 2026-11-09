/*
 * 积分服务 Redis key 常量。
 * 职责：集中定义日积分计数、签到 BitMap、赛季榜 ZSet 的 key 前缀与拼接规则，避免各处硬编码。
 * 所属层：constants（基础设施）。
 * 被谁调用：PointsService（日计数）、SignService（签到位图）、BoardService（榜单与重建锁）。
 * 依赖：无。
 */
package com.yuedong.points.constants;

/**
 * Redis key 规范。
 *
 * <p>各常量均为「前缀 + 业务段」，实际 key 由调用方追加日期、用户或赛季后缀：
 * <ul>
 *   <li>{@link #BOARD_TOTAL}：ZSet，member=userId，score=赛季累计积分，key 形如 {@code yuedong:board:total:{seasonId}}；</li>
 *   <li>{@link #DAILY_TOTAL}：String，当日全类型积分合计，key 形如 {@code yuedong:points:daily:total:{yyyy-MM-dd}:{userId}}；</li>
 *   <li>{@link #DAILY_TYPE}：String，当日单运动类型积分，key 形如 {@code yuedong:points:daily:type:{yyyy-MM-dd}:{userId}:{sportType}}；</li>
 *   <li>{@link #SIGN}：BitMap，第 n-1 位表示当月第 n 天是否签到，key 形如 {@code yuedong:sign:{userId}:{yyyyMM}}。</li>
 * </ul>
 * 约束：key 一旦上线即与线上数据绑定，修改会导致历史计数与签到记录「失效」，需谨慎。
 */
public interface RedisKeys {
    String PREFIX = "yuedong:";
    String BOARD_TOTAL = PREFIX + "board:total:";
    // 以下两个日计数 key 由 Lua 脚本 add_points.lua 原子读改写，TTL 在脚本内统一设为 2 天。
    String DAILY_TOTAL = PREFIX + "points:daily:total:";
    String DAILY_TYPE = PREFIX + "points:daily:type:";
    String SIGN = PREFIX + "sign:";
}
